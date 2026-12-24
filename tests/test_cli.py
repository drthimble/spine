# tests/test_cli.py
import errno
import lzma
import re
import shutil
from contextlib import closing
from dataclasses import fields
from pathlib import Path

import pytest

from spine.archive import Archive
from spine.cli import main
from spine.ingest import IngestSummary
from spine.normalizer import NORMALIZERS
from spine.sink.runner import SyncSummary
from tests.cli_helpers import (BASE, FIX, LORA, ONE_SINK, WIKI, assert_said, delete_setup,
                               enrich_block, enrich_now, hindsight_posts, hindsight_sink,
                               log_state, runs, toml)
from tests.fakes import FailingDeleteSink, NoDeleteSink
from tests.helpers import (AUTHOR_LINE, FOUR_EVENT_FILES, LATIN1_REASON, REMINDERS,
                           capture_posts, copy_to, dir_with_a_latin1_file, export_zip, ingest_copy,
                           needs_an_unlistable_folder, needs_git, raising, read_events,
                           unlistable_folder, unsearchable_folder)

FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"
FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
FIX_OPENWEBUI = Path(__file__).parent / "fixtures" / "openwebui"

@pytest.mark.parametrize("source", FOUR_EVENT_FILES)
def test_cli_ingest_then_stats(tmp_path, capsys, source):
    db = tmp_path / "db"
    path = copy_to(tmp_path, FOUR_EVENT_FILES[source])     # most formats remove it once in
    assert main(["ingest", str(path), "--source", source, "--db", str(db)]) == 0
    assert "n_new=4" in capsys.readouterr().out
    assert main(["stats", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"count=4 max_offset=4 sources={{'{NORMALIZERS[source].source}': 4}}")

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

def test_cli_export_import_report_events_and_deleted(tmp_path, capsys):
    db1 = tmp_path / "db1"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db1)])
    dump = tmp_path / "dump.jsonl"
    capsys.readouterr()
    assert main(["export", str(dump), "--db", str(db1)]) == 0
    assert capsys.readouterr().out.strip() == f"exported events=4 deleted=0 -> {dump}"
    assert len(dump.read_text(encoding="utf-8").splitlines()) == 4
    db2 = tmp_path / "db2"
    assert main(["import", str(dump), "--db", str(db2)]) == 0
    assert capsys.readouterr().out.strip() == f"imported events=4 deleted=0 -> {db2}"
    (run,) = runs(db2)
    assert (run.command, run.rc) == ("import", 0) and run.finished_at is not None
    assert run.details == {"import": {"path": str(dump), "events": 4, "deleted": 0}}
    assert main(["stats", "--db", str(db2)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "count=4 max_offset=4 sources={'perplexity': 4}")

def test_cli_import_of_an_edited_dump_fails_with_rc_2(tmp_path, capsys):
    import json
    from spine.log import EventLog

    db1 = tmp_path / "db1"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db1)])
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
    assert not db2.exists()                    # checked before the database (or a run record)
    log = EventLog(db2)
    assert read_events(log) == []
    log.close()

def test_cli_import_of_a_missing_file_fails_with_rc_2(tmp_path, capsys):
    path = tmp_path / "nope.jsonl"
    assert main(["import", str(path), "--db", str(tmp_path / "db")]) == 2
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert out[0].startswith(f"import failed: cannot read {path}: ")

def test_cli_export_into_a_missing_directory_fails_with_rc_2(tmp_path, capsys):
    db = tmp_path / "db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    capsys.readouterr()
    out = tmp_path / "no" / "dump.jsonl"
    assert main(["export", str(out), "--db", str(db)]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("export failed: ") and str(out) in lines[0]

def test_a_failed_export_leaves_the_earlier_dump_as_it_was(tmp_path, monkeypatch, capsys):
    from spine.log import EventLog

    db = tmp_path / "db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    out = tmp_path / "backup" / "dump.jsonl"
    out.parent.mkdir()
    assert main(["export", str(out), "--db", str(db)]) == 0
    before = out.read_bytes()
    events = EventLog.read_with_offsets

    def fail_after_the_first_event(log, from_offset=0):
        yield next(events(log, from_offset))
        raise OSError("disk full")

    monkeypatch.setattr(EventLog, "read_with_offsets", fail_after_the_first_event)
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

@needs_an_unlistable_folder
def test_export_of_a_db_in_a_folder_that_cannot_be_searched_is_one_line(tmp_path, capsys):
    db = tmp_path / "db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    capsys.readouterr()
    with unsearchable_folder(tmp_path, db) as folder:
        assert main(["export", str(tmp_path / "out.jsonl"), "--db", str(folder / "db")]) == 2
    # It is there, it cannot be reached: opening it says why, as for every command.
    assert capsys.readouterr().out.splitlines() == [
        f"cannot use the database {folder / 'db'}: unable to open database file"]

def test_export_to_a_symlink_loop_is_one_line(tmp_path, capsys):
    db = tmp_path / "db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    loop = tmp_path / "loop.jsonl"
    loop.symlink_to(loop)
    capsys.readouterr()
    assert main(["export", str(loop), "--db", str(db)]) == 2
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"export failed: cannot write {loop}: [Errno {errno.ELOOP}] ")
    assert loop.is_symlink() and list(tmp_path.glob("*.tmp")) == []

def test_export_whose_mode_cannot_be_set_is_one_line(tmp_path, monkeypatch, capsys):
    """Only a file system without modes may refuse the dump its mode; any other error of
    chmod (here an I/O error) fails the export like any write error: rc 2, one line, no dump
    and no temp file."""
    from spine import fsio

    db = tmp_path / "db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    out = tmp_path / "out.jsonl"

    def fchmod(fd, mode):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(fsio.os, "fchmod", fchmod)
    capsys.readouterr()
    assert main(["export", str(out), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"export failed: cannot write {out}: [Errno {errno.EIO}] Input/output error"]
    assert not out.exists() and list(tmp_path.glob("*.tmp")) == []

@pytest.mark.parametrize("through_a_link", [False, True])
def test_export_onto_the_database_itself_is_refused(tmp_path, capsys, through_a_link):
    """The dump would replace the SSOT it is a backup of: refused before anything is opened or
    written, also through a symlink to the database."""
    db = tmp_path / "k.db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    out = db
    if through_a_link:
        out = tmp_path / "latest.jsonl"
        out.symlink_to(db)
    before = db.read_bytes()
    capsys.readouterr()
    assert main(["export", str(out), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"export failed: {out} is the database {db}"]
    assert db.read_bytes() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        ["k.db", "latest.jsonl"] if through_a_link else ["k.db"])

@pytest.mark.parametrize("out", [".", "/", "", "sub"])
def test_export_into_a_folder_is_an_error(tmp_path, monkeypatch, capsys, out):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sub").mkdir()
    db = tmp_path / "db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    shown = str(Path(out))                           # "" shows as "."
    assert main(["export", out, "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"export failed: cannot write {shown}: [Errno 21] Is a directory: '{shown}'")
    assert list(tmp_path.rglob("*.tmp")) == []

def test_cli_sync_against_fake(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from spine.log import EventLog
    from tests.fakes import FakeSink

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    fake = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: fake)
    cfg = toml(tmp_path, f'db = "{db}"\n' + ONE_SINK)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0 and fake.calls == 1

def test_cli_rejects_unknown_source(capsys):
    import pytest
    with pytest.raises(SystemExit):              # argparse exits on an invalid choice
        main(["ingest", "x.md", "--source", "nope", "--db", "y"])
    assert "invalid choice" in capsys.readouterr().err


def test_cli_explicit_missing_config_is_hard_error(tmp_path, capsys):
    rc = main(["stats", "--config", str(tmp_path / "nope.toml")])
    assert rc == 2
    assert "config" in capsys.readouterr().out.lower()


def test_cli_stats_uses_db_from_config(tmp_path, capsys):
    # ingest into a known db, then point stats at it purely via config.
    db = tmp_path / "fromcfg.db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    cfg = toml(tmp_path, f'db = "{db}"\n')
    rc = main(["stats", "--config", str(cfg)])
    assert rc == 0
    assert "count=4" in capsys.readouterr().out


def test_cli_db_flag_overrides_config(tmp_path, capsys):
    db = tmp_path / "real.db"
    main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    cfg = toml(tmp_path, 'db = "/nonexistent/should-not-be-used.db"\n')
    rc = main(["stats", "--config", str(cfg), "--db", str(db)])  # flag wins
    assert rc == 0
    assert "count=4" in capsys.readouterr().out


def test_cli_ingest_all_from_config(tmp_path, capsys):
    # two [[sources]] entries: a perplexity dir and a chatgpt folder (conversations.json).
    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "all.db"
    cfg = toml(tmp_path, f"""
db = "{db}"

[[sources]]
path = "{copy_to(tmp_path, FIX)}"
format = "perplexity"

[[sources]]
path = "{gpt_dir}"
format = "chatgpt"
""")
    rc = main(["ingest", "--config", str(cfg)])      # no path, no --source
    assert rc == 0
    out = capsys.readouterr().out
    assert "[perplexity]" in out and "[chatgpt]" in out   # both entries' per-entry lines
    # TOTAL line aggregates across entries: 5 perplexity .md + 1 chatgpt conversations.json
    assert "TOTAL n_files=6" in out
    # both sources landed in the same db:
    main(["stats", "--config", str(cfg)])
    stats_out = capsys.readouterr().out
    assert "perplexity" in stats_out and "chatgpt" in stats_out


def test_cli_ingest_no_path_no_config_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)                        # no ./spine.toml here
    rc = main(["ingest"])
    assert rc == 2
    assert "[[sources]]" in capsys.readouterr().out.lower()


def test_cli_sync_args_from_config(tmp_path, monkeypatch):
    from spine import wiring
    from spine.log import EventLog
    from tests.fakes import FakeSink

    db = tmp_path / "s.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    captured = {}

    def fake_build(resolved, prepared):
        captured["provider"] = resolved.config.provider
        captured["base_url"] = resolved.config.base_url
        captured["bank"] = resolved.config.bank
        captured["api_key"] = resolved.config.api_key
        return FakeSink()

    monkeypatch.setattr(wiring, "build_sink", fake_build)
    cfg = toml(tmp_path, f"""
db = "{db}"

[hindsight.main]
url = "http://cfg-host:8989"
token_file = "hs.key"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"
""")
    (tmp_path / "hs.key").write_text("cfgtok\n", encoding="utf-8")
    rc = main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert captured == {"provider": "hindsight", "base_url": "http://cfg-host:8989",
                        "bank": "knowledge", "api_key": "cfgtok"}


# --- a sink's api_key comes from its file (or environment variable), never from spine.toml ---

def _api_key_file_config(tmp_path):
    """One chat in an SSOT and a spine.toml whose Hindsight sink 'main' reads its api_key from
    secrets/hs.key next to it (not created here); returns (spine.toml, the key file)."""
    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n'
               + hindsight_sink(conn='token_file = "secrets/hs.key"\n'))
    return cfg, tmp_path / "secrets" / "hs.key"


def test_sync_sends_the_api_key_from_its_file(tmp_path, monkeypatch):
    cfg, key = _api_key_file_config(tmp_path)
    key.parent.mkdir()
    key.write_text("s3cr3t\n", encoding="utf-8")
    calls = capture_posts(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [call["auth"] for call in calls] == ["Bearer s3cr3t"]


def test_sync_names_a_missing_api_key_file_not_the_key(tmp_path, monkeypatch, capsys):
    cfg, key = _api_key_file_config(tmp_path)
    calls = capture_posts(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert (f"sink 'main': the token file {str(key)!r} cannot be read "
            f"(No such file or directory)") in capsys.readouterr().out.splitlines()
    assert calls == []                                     # the sink posts nothing


def test_cli_sync_missing_sink_config_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)                            # no ./spine.toml
    rc = main(["sync"])
    assert rc == 2
    assert capsys.readouterr().out.splitlines() == [
        "sync: no sink is defined; add a [sinks.<name>] to spine.toml (or pass --config)"]


def test_cli_sync_unknown_provider_in_config_errors(tmp_path, capsys):
    cfg = toml(tmp_path, f"""
db = "{tmp_path / 's.db'}"

[sinks.main]
provider = "bogus"
base_url = "http://x"
bank = "knowledge"
""")
    rc = main(["sync", "--config", str(cfg)])
    assert rc == 2
    out = capsys.readouterr().out.lower()
    assert "bogus" in out and "hindsight" in out   # names the bad value + the valid option(s)


def test_cli_run_ingests_then_syncs(tmp_path, monkeypatch):
    from spine import wiring
    from tests.fakes import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: fake)
    cfg = toml(tmp_path, f"""
db = "{db}"

[[sources]]
path = "{gpt_dir}"
format = "chatgpt"

[hindsight.main]
url = "http://x"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"
""")
    rc = main(["run", "--config", str(cfg)])
    assert rc == 0
    assert fake.calls == 1          # sync ran after ingest and projected the conversation


def test_cli_ingest_all_continues_past_bad_entry(tmp_path, capsys):
    db = tmp_path / "mix.db"
    cfg = toml(tmp_path, f"""
db = "{db}"

[[sources]]
path = "{tmp_path / 'missing-dir'}"
format = "chatgpt"

[[sources]]
path = "{copy_to(tmp_path, FIX)}"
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
                       "n_rejected=1 n_removed=1")
    r = runs(db)[0]
    assert r.rc == 2
    assert r.details["ingest"]["rejected"] == [[str(latin1), LATIN1_REASON]]


def test_ingest_names_the_removed_export_zips(tmp_path, capsys):
    folder = tmp_path / "in"
    folder.mkdir()
    zipped = export_zip(folder)
    db = tmp_path / "db"
    assert main(["ingest", str(folder), "--source", "claude-chat-export", "--db", str(db)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == ("TOTAL n_files=1 n_new=4 n_duplicate=0 n_deleted=0 n_skipped=0 "
                       "n_rejected=0 n_removed=1")
    assert not zipped.exists()
    assert runs(db)[0].details["ingest"]["n_removed"] == 1


def test_an_export_zip_that_cannot_be_removed_is_named_but_rc_stays_0(tmp_path, capsys,
                                                                     monkeypatch):
    zipped = export_zip(tmp_path)

    def unlink(self, missing_ok=False):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "unlink", unlink)
    db = tmp_path / "db"
    assert main(["ingest", str(zipped), "--source", "claude-chat-export", "--db", str(db)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert (f"    NOT REMOVED {zipped}: PermissionError: [Errno 13] Permission denied: "
            f"'{zipped}'") in out
    assert out[-1] == ("TOTAL n_files=1 n_new=4 n_duplicate=0 n_deleted=0 n_skipped=0 "
                       "n_rejected=0")
    r = runs(db)[0]
    assert r.rc == 0
    assert r.details["ingest"]["unremoved"] == [
        [str(zipped), f"PermissionError: [Errno 13] Permission denied: '{zipped}'"]]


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


@needs_an_unlistable_folder
def test_ingest_of_an_unlistable_subfolder_ends_with_rc_2(tmp_path, capsys):
    cc = tmp_path / "cc"
    cc.mkdir()
    shutil.copy(FIX_CLAUDE_CODE / "linear.jsonl", cc)
    db = tmp_path / "db"
    with unlistable_folder(cc, FIX_CLAUDE_CODE / "forks.jsonl") as sub:
        assert main(["ingest", str(cc), "--source", "claude-code", "--db", str(db)]) == 2
    out = capsys.readouterr().out.splitlines()
    (rejected,) = [line for line in out if line.startswith("    REJECTED ")]
    assert rejected.startswith(f"    REJECTED {sub}: cannot read {sub}: [Errno 13] ")
    assert out[-1] == ("TOTAL n_files=2 n_new=4 n_duplicate=0 n_deleted=0 n_skipped=0 "
                       "n_rejected=1")


def test_run_goes_on_after_a_rejected_file_and_ends_with_rc_2(tmp_path, monkeypatch):
    from spine import wiring
    from tests.fakes import FakeSink

    folder, _ = dir_with_a_latin1_file(tmp_path, BASE)
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: fake)
    cfg = toml(tmp_path, f'db = "{db}"\n\n[[sources]]\npath = "{folder}"\n'
                         f'format = "perplexity"\n' + ONE_SINK)
    assert main(["run", "--config", str(cfg)]) == 2
    assert fake.calls == 1                           # the sync ran
    r = runs(db)[0]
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
    assert runs(db)[0].details["error"] == last


def test_cli_sync_tags_filter_routes(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f"""
db = "{db}"
[[sources]]
path = "{copy_to(tmp_path, BASE)}"
format = "perplexity"
[hindsight.med]
url = "http://x"
[sinks.med]
provider = "hindsight"
hindsight = "med"
bank = "med"
tags = ["medical"]
[hindsight.garden]
url = "http://x"
[sinks.garden]
provider = "hindsight"
hindsight = "garden"
bank = "garden"
tags = ["garden"]
""" + enrich_block(tmp_path))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    enrich_now(db, ("medical",))                                 # doc now enriched as medical

    sinks = {}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        sinks.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    assert cli.main(["sync", "--config", str(cfg)]) == 0
    assert sinks["med"].calls == 1                               # matching filter -> pushed
    assert sinks["garden"].calls == 0                            # non-match -> excluded


_NON_LLM_MSG = ("sink {name!r}: needs the enrichment for its tags filter but no [enrich] is "
                "configured (non-LLM mode)")


def test_cli_tags_filter_without_enrich_is_a_config_error(tmp_path, monkeypatch, capsys):
    from spine import wiring
    from tests.fakes import FakeSink
    from spine.sink.cursor import CursorStore

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f"""
db = "{db}"
[hindsight.med]
url = "http://x"
[sinks.med]
provider = "hindsight"
hindsight = "med"
bank = "med"
tags = ["medical"]
[hindsight.all]
url = "http://x"
[sinks.all]
provider = "hindsight"
hindsight = "all"
bank = "all"
""")
    sinks = {}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        sinks.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    msg = _NON_LLM_MSG.format(name="med")
    assert msg in out.splitlines() and out.count("non-LLM mode") == 1   # printed once
    cur = CursorStore(db)
    assert cur.get("hindsight", "med") == 0                # the filtered sink did not run at all
    assert cur.pending_get("hindsight", "med") == set()   # ...and parked nothing
    cur.close()
    assert sinks["all"].calls == 1                         # the other sink still ran
    r = runs(db)[0]
    assert r.details["sinks"]["med"] == {"error": msg}
    assert r.details["sinks"]["all"]["n_items"] == 1


def test_cli_hindsight_waits_for_a_current_enrichment_when_enrich_configured(tmp_path,
                                                                            monkeypatch):
    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n[[sources]]\n'
                         f'path = "{copy_to(tmp_path, BASE)}"\nformat = "perplexity"\n'
                         + ONE_SINK + enrich_block(tmp_path))
    posted = hindsight_posts(monkeypatch)
    assert main(["ingest", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert posted == []                                    # not enriched yet: Hindsight waits
    assert runs(db)[0].details["sinks"]["main"]["n_deferred"] == 1

    enrich_now(db, ("ai",))
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [item["tags"] for item in posted] == [["ai"]]   # pushed once, already with its tags


def test_cli_hindsight_pushes_immediately_without_enrich(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n[[sources]]\n'
                         f'path = "{copy_to(tmp_path, BASE)}"\nformat = "perplexity"\n'
                         + ONE_SINK)
    posted = hindsight_posts(monkeypatch)
    assert main(["run", "--config", str(cfg)]) == 0
    assert len(posted) == 1 and "tags" not in posted[0]    # non-LLM mode: at once, no tags
    assert runs(db)[0].details["sinks"]["main"]["n_deferred"] == 0


def test_cli_without_enrich_a_stored_enrichment_adds_no_tags(tmp_path, monkeypatch):
    """Non-LLM mode delivers without tags, even where an enrichment is stored (say, from before
    [enrich] was removed from the config)."""
    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n[[sources]]\n'
                         f'path = "{copy_to(tmp_path, BASE)}"\nformat = "perplexity"\n'
                         + ONE_SINK)
    assert main(["ingest", "--config", str(cfg)]) == 0
    enrich_now(db, ("ai",))
    posted = hindsight_posts(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert len(posted) == 1 and "tags" not in posted[0]    # delivered, with tags == ()


@needs_git
def test_sync_prints_side_wiki_tag_warnings(tmp_path, monkeypatch, capsys):
    """A side wiki whose _meta/tags.txt is invalid (another member's typo) leaves out only its
    tags: with a tags filter among the sinks synced, the sync prints the warning once, before
    the first sink, every sink still runs, and the sync ends with rc 2. The run log keeps the
    warning. Only a filter makes the list matter to the sync: without one among the sinks
    synced there is no warning."""
    from tests.wiki_helpers import git, init_repo, write_wiki_settings
    write_wiki_settings(init_repo(tmp_path / "wiki"))
    team = write_wiki_settings(init_repo(tmp_path / "team"))
    tag_file = team / "_meta" / "tags.txt"
    tag_file.write_text("Kunden\n", encoding="utf-8")
    git(team, "add", "-A")
    git(team, "commit", "-q", "-m", "tags")
    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + '[[sources]]\n'
                         f'path = "{copy_to(tmp_path, BASE)}"\nformat = "perplexity"\n'
                         + ONE_SINK + 'tags = ["ai"]\n' + WIKI + 'home = true\n'
                         + '[sinks.team]\nprovider = "wiki"\nrepo = "team"\n'
                         + enrich_block(tmp_path, "ai\n"))
    assert main(["ingest", "--config", str(cfg)]) == 0
    enrich_now(db, ("ai",))
    posted = hindsight_posts(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    warning = (f"sink 'team': its tag list _meta/tags.txt is invalid: {tag_file}:1: tag "
               f"'Kunden' is not a lowercase slug (a-z, 0-9, '-'); its tags are left out")
    assert out[0] == f"WARNING: {warning}"
    assert out.count(f"WARNING: {warning}") == 1
    assert [line for line in out if line.startswith("--- sink:")] == [
        "--- sink: wiki ---", "--- sink: main ---", "--- sink: team ---"]
    assert not [line for line in out if "error" in line.lower()]
    assert len(posted) == 1                                  # the Hindsight sink delivered
    (r,) = runs(db, 1)
    assert (r.command, r.rc, r.details["warnings"]) == ("sync", 2, [warning])

    assert main(["sync", "--sink", "wiki", "--config", str(cfg)]) == 0      # no filter there
    assert "WARNING" not in capsys.readouterr().out
    # The app (SPINE_MESSAGES=json) gets the warning's code just before it.
    from spine.messages import MESSAGES_ENV
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["sync", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.side.invalid", f"WARNING: {warning}")


def _pre(log, store, sink, tags=(), cfg=None):
    """wiring.preconditions_for for `sink` (named 's') as `sync` calls it."""
    from spine import wiring
    from spine.config import SinkConfig
    from spine.enrich.tags import tag_list
    from spine.sink import ResolvedSink
    resolved = ResolvedSink(SinkConfig(name="s", provider="hindsight", tags=tuple(tags)))
    return wiring.preconditions_for(resolved, sink, log, store, cfg.enrich if cfg else None,
                                    tag_error=tag_list(cfg).error)


def _pre_error(log, store, sink, tags=(), cfg=None) -> str:
    """The text of the SinkSetupError _pre raises."""
    from spine.wiring import SinkSetupError
    with pytest.raises(SinkSetupError) as refused:
        _pre(log, store, sink, tags, cfg)
    return refused.value.text


def _enrich_cfg(tags):
    from spine.config import Config, EnrichConfig
    return Config(enrich=EnrichConfig(base_url="http://x", model="m", tags=str(tags)))


def test_cli_preconditions_follow_requires_uses_and_enrich(tmp_path):
    from spine.enrich.store import EnrichStore
    from spine.log import EventLog
    from spine.sink.hindsight import HindsightSink
    from spine.sink.preconditions import EnrichmentCurrent
    from spine.sink.radar import RadarSink

    tags = tmp_path / "tags.txt"
    tags.write_text("ai\nhomelab\n", encoding="utf-8")
    db = tmp_path / "t.db"
    log, store = EventLog(db), EnrichStore(db)
    enrich = _enrich_cfg(tags)
    hindsight, radar = HindsightSink("http://x", "k", namespace="c/k"), RadarSink("http://x", "r")

    class _Requires:                                       # a sink type that cannot do without
        namespace = ""
        enrichment = "required"

    def pre(sink, tags=(), cfg=None):
        return _pre(log, store, sink, tags, cfg)

    def pre_error(sink, tags=(), cfg=None):
        return _pre_error(log, store, sink, tags, cfg)

    assert pre(radar) == []                                # needs nothing, uses nothing
    assert pre(radar, cfg=enrich) == []                    # the radar uses no enrichment
    assert pre(hindsight) == []                            # uses tags, but no [enrich]: at once
    (gate,) = pre(hindsight, cfg=enrich)                   # uses tags and [enrich] exists
    assert isinstance(gate, EnrichmentCurrent) and gate.store is store
    (gate,) = pre(radar, tags=("ai",), cfg=enrich)         # a tags filter needs tags
    assert isinstance(gate, EnrichmentCurrent)
    assert pre_error(radar, tags=("ai",)) == _NON_LLM_MSG.format(name="s")
    assert pre_error(_Requires()) == (
        "sink 's': needs the enrichment but no [enrich] is configured (non-LLM mode)")
    (gate,) = pre(_Requires(), cfg=enrich)
    assert isinstance(gate, EnrichmentCurrent)

    gone = tmp_path / "gone.txt"                           # configured, but cannot be read
    unreadable = _enrich_cfg(gone)
    gone_msg = (f"sink 's': the [enrich] tag list {str(gone)!r} cannot be read "
                f"(No such file or directory)")
    assert pre(radar, cfg=unreadable) == []                # needs nothing: unaffected
    (gate,) = pre(hindsight, cfg=unreadable)               # only uses tags: waits, no error
    assert isinstance(gate, EnrichmentCurrent)
    assert pre_error(radar, tags=("ai",), cfg=unreadable) == gone_msg   # the filter needs it

    invalid = tmp_path / "invalid.txt"                     # readable, but not a tag list
    invalid.write_text("Medical\n", encoding="utf-8")
    assert pre_error(radar, tags=("ai",), cfg=_enrich_cfg(invalid)) == (
        f"sink 's': the [enrich] tag list is invalid: {invalid}:1: tag 'Medical' is not a "
        f"lowercase slug (a-z, 0-9, '-')")
    (gate,) = pre(hindsight, cfg=_enrich_cfg(invalid))
    assert isinstance(gate, EnrichmentCurrent)
    log.close(); store.close()


def test_cli_required_enrichment_waits_and_is_an_error_without_enrich(tmp_path):
    from spine.enrich.store import EnrichStore
    from spine.log import EventLog
    from spine.sink.preconditions import EnrichmentCurrent

    tags = tmp_path / "tags.txt"
    tags.write_text("ai\n", encoding="utf-8")
    db = tmp_path / "t.db"
    log, store = EventLog(db), EnrichStore(db)
    enrich = _enrich_cfg(tags)

    def sink(**declared):
        return type("_Sink", (), {"namespace": "", **declared})()

    (gate,) = _pre(log, store, sink(enrichment="required"), cfg=enrich)
    assert isinstance(gate, EnrichmentCurrent)
    (gate,) = _pre(log, store, sink(enrichment="used"), cfg=enrich)
    assert isinstance(gate, EnrichmentCurrent)
    assert _pre_error(log, store, sink(enrichment="required")) == (
        "sink 's': needs the enrichment but no [enrich] is configured (non-LLM mode)")
    assert _pre_error(log, store, sink(enrichment="required"), tags=("ai",)) == (
        "sink 's': needs the enrichment but no [enrich] is configured (non-LLM mode)")
    assert _pre(log, store, sink(enrichment="used")) == []   # non-LLM: at once
    log.close(); store.close()


_WAITING_WARNING = ("  WARNING: 1 conversation(s) wait for a current enrichment and none were "
                    "pushed — run `spine enrich` (or `run --enrich`).")


def test_cli_sync_warns_when_nothing_enriched_yet(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink
    from spine.log import EventLog

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    cfg = toml(tmp_path, f"""
db = "{db}"
[hindsight.main]
url = "http://x"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"
tags = ["medical"]
""" + enrich_block(tmp_path))
    fake = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: fake)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0                                  # deferral is NOT a failure
    out = capsys.readouterr().out
    assert _WAITING_WARNING in out.splitlines()
    assert "deferred=1" in out and fake.calls == 0


# --- multi-sink fan-out -------------------------------------------------------------------

_TWO_SINKS = """
[hindsight.a]
url = "http://x"
[sinks.a]
provider = "hindsight"
hindsight = "a"
bank = "bank-a"
[hindsight.b]
url = "http://x"
[sinks.b]
provider = "hindsight"
hindsight = "b"
bank = "bank-b"
"""


def _ingest_one(tmp_path):
    from spine.log import EventLog
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    return db


def test_cli_sync_skips_a_sink_whose_missing_bank_it_may_not_create(tmp_path, monkeypatch,
                                                                    capsys):
    """create_bank = false: the bank is missing, so that sink is skipped with one error line
    (rc 2) and nothing is posted to it; the other sink still delivers. Its cursor stays, so once
    the bank exists the next sync delivers the chat without --replay."""
    from spine import cli
    from tests.cli_helpers import fake_bank, hindsight_sink

    bank = fake_bank(monkeypatch)
    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + hindsight_sink("full", "spine_full")
               + "create_bank = false\n" + hindsight_sink("other", "other_bank"))
    assert cli.main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert ("sink 'full': bank spine_full does not exist (create_bank = false): create it in "
            "Hindsight first, e.g. import its template") in out
    assert "spine_full" not in bank.posts and bank.posts["other_bank"]
    bank.docs["spine_full"] = {}                 # the bank is created (e.g. its template imported)
    assert cli.main(["sync", "--config", str(cfg), "--sink", "full"]) == 0
    assert [item["document_id"].split("#")[0] for item in bank.posts["spine_full"]] == \
        [item["document_id"].split("#")[0] for item in bank.posts["other_bank"]]


def test_cli_delete_does_not_need_the_bank_a_sink_may_not_create(tmp_path, monkeypatch):
    """Only a sync checks for the bank: a chat is deleted although the bank does not exist."""
    from spine import cli
    from tests.cli_helpers import fake_bank, hindsight_sink, log_state

    fake_bank(monkeypatch)
    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + hindsight_sink("full", "spine_full")
               + "create_bank = false\n")
    from spine.log import EventLog
    log = EventLog(db)
    (doc,) = log.document_ids()
    log.close()
    assert cli.main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    assert log_state(db, doc)[1] is True


def test_cli_sync_fans_out_to_all_sinks(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        seen.append(resolved.config.bank) or FakeSink(namespace=resolved.config.bank)))
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert seen == ["bank-a", "bank-b"]          # no --sink -> every sink, declaration order


def test_cli_sync_sink_flag_narrows_to_one_sink(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        seen.append(resolved.config.bank) or FakeSink(namespace=resolved.config.bank)))
    rc = cli.main(["sync", "--config", str(cfg), "--sink", "b"])
    assert rc == 0
    assert seen == ["bank-b"]                     # --sink b picks that one alone


def test_cli_sync_unknown_sink_name_is_error(tmp_path, capsys):
    cfg = toml(tmp_path, f'db = "{tmp_path / "t.db"}"\n' + _TWO_SINKS)
    rc = main(["sync", "--config", str(cfg), "--sink", "nope"])
    assert rc == 2
    out = capsys.readouterr().out
    assert "nope" in out and "defined" in out                  # lists the valid names


@pytest.mark.parametrize("cmd", ["sync", "run"])
@pytest.mark.parametrize("flag", [["--provider", "hindsight"], ["--bank", "x"],
                                  ["--base-url", "http://x"], ["--api-key", "k"],
                                  ["--timeout", "1"], ["--tags", "a"], ["--include-untagged"]],
                         ids=lambda flag: flag[0])
def test_sync_and_run_take_no_sink_flags_but_sink_and_replay(tmp_path, capsys, cmd, flag):
    """A sink is configured in spine.toml alone: these flags are unknown arguments (never read
    as an abbreviation of a flag the command keeps)."""
    cfg = toml(tmp_path, f'db = "{tmp_path / "t.db"}"\n' + ONE_SINK)
    with pytest.raises(SystemExit) as exc:
        main([cmd, "--config", str(cfg), *flag])
    assert exc.value.code == 2
    assert f"unrecognized arguments: {' '.join(flag)}" in capsys.readouterr().err
    assert not (tmp_path / "t.db").exists()


@pytest.mark.parametrize("cmd", ["sync", "run"])
@pytest.mark.parametrize("sink", [[], ["--sink", "x"]], ids=["fan-out", "--sink"])
def test_sync_and_run_refuse_a_config_without_a_sink(tmp_path, capsys, cmd, sink):
    """Without a sink there is nothing to sync: `run` refuses before it reads anything in."""
    from spine.log import EventLog

    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n\n[[sources]]\npath = "{copy_to(tmp_path, FIX)}"\n'
                         f'format = "perplexity"\n')
    assert main([cmd, "--config", str(cfg), *sink]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"{cmd}: no sink is defined; add a [sinks.<name>] to spine.toml (or pass --config)"]
    if cmd == "run":
        with closing(EventLog(db)) as log:
            assert log.max_offset() == 0                   # nothing was read in


def test_run_enrich_without_a_sink_refuses_before_the_llm(tmp_path, monkeypatch, capsys):
    """`run --enrich` without a sink refuses before it builds the LLM client or reads
    anything in; the run log records the refusal."""
    from spine import wiring
    from spine.log import EventLog
    from tests.fakes import FakeChatClient

    llms = []
    monkeypatch.setattr(wiring, "build_llm_client",
                        lambda cfg: llms.append(cfg) or FakeChatClient([]))
    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n[[sources]]\npath = "{copy_to(tmp_path, FIX)}"\n'
                         f'format = "perplexity"\n' + enrich_block(tmp_path))
    message = "run: no sink is defined; add a [sinks.<name>] to spine.toml (or pass --config)"
    assert main(["run", "--enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [message]
    assert llms == []                                       # no LLM client built
    (r,) = runs(db)
    assert (r.command, r.details) == ("run", {"error": message})
    with closing(EventLog(db)) as log:
        assert log.max_offset() == 0                        # nothing was read in


def test_the_sink_flags_and_their_routing_rule_are_gone():
    from spine import config, wiring

    assert not hasattr(wiring, "SinkFlags") and not hasattr(wiring, "sink_flags")
    assert not hasattr(wiring, "add_sink_flags") and hasattr(wiring, "add_sync_flags")
    assert not hasattr(config, "resolve_routing")


def test_cli_run_fans_out_to_all_sinks(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    cfg = toml(tmp_path, f'db = "{db}"\n[[sources]]\npath = "{gpt_dir}"\n'
                         f'format = "chatgpt"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        seen.append(resolved.config.bank) or FakeSink(namespace=resolved.config.bank)))
    rc = cli.main(["run", "--config", str(cfg)])
    assert rc == 0
    assert seen == ["bank-a", "bank-b"]          # ingest once, then sync fans out to both


def test_cli_sync_fanout_applies_per_sink_routing(tmp_path, monkeypatch):
    # One medical doc, two routed sinks in ONE fan-out run: the medical sink takes it, the
    # garden sink excludes it. This is the multi-bank routing workflow in a single command.
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f"""
db = "{db}"
[[sources]]
path = "{copy_to(tmp_path, BASE)}"
format = "perplexity"
[hindsight.med]
url = "http://x"
[sinks.med]
provider = "hindsight"
hindsight = "med"
bank = "med-bank"
tags = ["medical"]
[hindsight.garden]
url = "http://x"
[sinks.garden]
provider = "hindsight"
hindsight = "garden"
bank = "garden-bank"
tags = ["garden"]
""" + enrich_block(tmp_path))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    enrich_now(db, ("medical",))                                 # doc enriched as medical

    by_bank = {}

    def build(resolved, prepared):
        by_bank[resolved.config.bank] = FakeSink(namespace=resolved.config.bank)
        return by_bank[resolved.config.bank]

    monkeypatch.setattr(wiring, "build_sink", build)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert by_bank["med-bank"].calls == 1        # medical matched the med filter
    assert by_bank["garden-bank"].calls == 0     # excluded from the garden sink


def test_cli_sync_one_sink_failure_does_not_block_others(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)

    class Boom:                                  # a sink whose every upsert errors
        def __init__(self, namespace):
            self.namespace = namespace

        def upsert(self, doc, *, async_=False):
            raise RuntimeError("boom")

    good = FakeSink(namespace="bank-b")
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        Boom("bank-a") if resolved.config.bank == "bank-a" else good))
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 2                               # the failing sink makes the overall rc nonzero
    assert good.calls == 1                        # ...but the healthy sink still ran (isolation)


def test_each_sink_is_built_from_its_own_values_only(tmp_path, monkeypatch):
    """In fan-out, every sink is built from its own table alone: the second sink keeps its
    constructor's defaults (timeout, no api_key), nothing the first one set."""
    from spine import wiring
    from spine.sink import SINK_BUILDERS
    from tests.fakes import FakeSink

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\nauthor = "Ada Example"\n' + """
[hindsight.a]
url = "http://a"
token_env = "SPINE_TEST_KEY_A"
[sinks.a]
provider = "hindsight"
hindsight = "a"
bank = "a"
timeout = 5
with_author = true
[sinks.b]
provider = "radar"
base_url = "http://b"
bank = "b"
""")
    built = {}

    def build(resolved, prepared):
        # The real builder; nothing is ever posted to it.
        built[resolved.config.name] = SINK_BUILDERS[resolved.config.provider](resolved, prepared)
        return FakeSink(resolved.config.bank)

    monkeypatch.setattr(wiring, "build_sink", build)
    monkeypatch.setenv("SPINE_TEST_KEY_A", "ka")
    assert main(["sync", "--config", str(cfg)]) == 0
    a, b = built["a"], built["b"]
    assert (a._timeout, a._api_key, a._author) == (5.0, "ka", "Ada Example")
    assert (b._timeout, b._api_key) == (120.0, None)


def test_cli_sync_fanout_advances_each_cursor_independently(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink
    from spine.sink.cursor import CursorStore

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        FakeSink(namespace=resolved.config.bank)))
    assert cli.main(["sync", "--config", str(cfg)]) == 0
    cur = CursorStore(db)
    a, b = cur.get("hindsight", "bank-a"), cur.get("hindsight", "bank-b")
    cur.close()
    assert a == b == 4                          # each bank got its own cursor, both at head


def test_cli_sync_replay_re_pushes_every_sink(tmp_path, monkeypatch):
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink

    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        FakeSink(namespace=resolved.config.bank)))
    assert cli.main(["sync", "--config", str(cfg)]) == 0        # advances both cursors to head

    counts = {}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        counts.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    assert cli.main(["sync", "--config", str(cfg), "--replay"]) == 0
    assert counts["bank-a"].calls == counts["bank-b"].calls == 1   # replay rebuilt both


def _two_auto_sinks(db, second_url: str | None) -> str:
    """Two auto Hindsight sinks on the bank "shared": `second` on a server of its own at
    `second_url`, or (None) on the connection of `first`."""
    second = "mini"
    text = (f'db = "{db}"\n[hindsight.mini]\nurl = "http://a"\n'
            '[sinks.first]\nprovider = "hindsight"\nhindsight = "mini"\nbank = "shared"\n')
    if second_url is not None:
        second = "work"
        text += f'[hindsight.work]\nurl = "{second_url}"\n'
    return text + (f'[sinks.second]\nprovider = "hindsight"\nhindsight = "{second}"\n'
                   'bank = "shared"\n')


def test_cli_sync_warns_on_two_sinks_sharing_a_bank(tmp_path, monkeypatch, capsys):
    # Two distinctly-named sinks on one connection and bank share one cursor: the second
    # projects nothing. Its name differs, so sync warns.
    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, _two_auto_sinks(db, None))
    posted = capture_posts(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert ("  WARNING: sink 'second' targets the same hindsight/mini/shared as 'first'; they "
            "share one cursor, so this run likely projects nothing for it (give it a distinct "
            "bank)") in out.splitlines()
    assert {call["url"] for call in posted} == {"http://a/v1/default/banks/shared/memories"}


def test_cli_sync_warns_on_two_connections_to_one_server_and_bank(tmp_path, monkeypatch,
                                                                    capsys):
    # A cursor each, but one bank: a chat both sinks take goes into it twice.
    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, _two_auto_sinks(db, "HTTP://A:80/") + _THIRD_ON_WORK)
    posted = capture_posts(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    warnings = [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line]
    assert warnings == [
        "  WARNING: sink 'second' writes into the same bank as 'first' (http://a · shared); "
        "chats both sinks take are delivered there twice (give it a distinct bank)",
        # the third shares the cursor of the second, not of the first
        "  WARNING: sink 'third' targets the same hindsight/work/shared as 'second'; they share "
        "one cursor, so this run likely projects nothing for it (give it a distinct bank)"]
    assert [call["url"] for call in posted] == [
        "http://a/v1/default/banks/shared/memories",
        "HTTP://A:80/v1/default/banks/shared/memories"]


_THIRD_ON_WORK = '[sinks.third]\nprovider = "hindsight"\nhindsight = "work"\nbank = "shared"\n'


def test_cli_sync_gives_the_same_bank_name_on_two_servers_a_cursor_each(tmp_path, monkeypatch,
                                                                         capsys):
    from spine.sink.cursor import CursorStore
    db = _ingest_one(tmp_path)
    cfg = toml(tmp_path, _two_auto_sinks(db, "http://b:2"))
    posted = capture_posts(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert "WARNING" not in capsys.readouterr().out
    sent = {}
    for call in posted:
        sent.setdefault(call["url"], []).append(call["body"]["items"][0]["document_id"])
    first, second = (sent.get(f"{url}/v1/default/banks/shared/memories")
                     for url in ("http://a", "http://b:2"))
    assert first and first == second                   # both servers got every chat
    with closing(CursorStore(db)) as cursor:
        assert cursor.get("hindsight", "mini/shared") == cursor.get("hindsight", "work/shared") > 0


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
    from spine import wiring
    from spine.log import EventLog
    from tests.fakes import FakeSink

    class _FailingFinishSink(FakeSink):
        def finish(self):
            raise RuntimeError("push rejected")

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    sink = _FailingFinishSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: sink)
    cfg = toml(tmp_path, f'db = "{db}"\n' + ONE_SINK)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 2 and sink.calls == 1
    assert "  FINISH FAILED: push rejected" in capsys.readouterr().out.splitlines()


def test_cli_ingest_report_prints_n_deleted(tmp_path, capsys):
    from spine.log import EventLog

    db = tmp_path / "db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (doc,) = log.document_ids()
    log.mark_deleted(doc, [doc], "2026-06-06T00:00:00+00:00")
    log.purge_document(doc)
    log.close()
    capsys.readouterr()
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 0
    entry, total = capsys.readouterr().out.splitlines()
    assert "n_new=0 n_duplicate=0 n_deleted=4 " in entry
    assert total.startswith("TOTAL ") and "n_new=0 n_duplicate=0 n_deleted=4 " in total


# --- spine delete / spine docs -----------------------------------------------------------------

def test_cli_delete_without_yes_previews_and_aborts(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    fake = FakeSink()
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, fake)
    capsys.readouterr()
    rc = main(["delete", doc, "--config", str(cfg)])
    assert rc == 2
    out = capsys.readouterr().out
    assert doc in out and "Wie kann ich aus Perplexity meine Chats exportieren?" in out
    assert "events: 4" in out and "branches: 1" in out and "main" in out
    assert out.rstrip().endswith("re-run with --yes to delete")
    assert log_state(db, doc) == (4, False) and fake.deleted == []


def test_cli_delete_preview_puts_the_code_before_its_question(tmp_path, monkeypatch, capsys):
    # The app (SPINE_MESSAGES=json) knows the preview by the code of its last line; without the
    # variable the output is the same but for the code's line.
    from spine.messages import MESSAGES_ENV
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink())
    argv = ["delete", doc, "--config", str(cfg)]
    capsys.readouterr()
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    assert main(argv) == 2
    plain = capsys.readouterr().out.splitlines()
    assert plain[-1] == "re-run with --yes to delete"
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(argv) == 2
    assert _message_lines(capsys.readouterr().out) == [*plain[:-1], "[delete.ask]", plain[-1]]


def test_cli_delete_with_yes_deletes_everywhere(tmp_path, monkeypatch, capsys):
    from spine.enrich.store import EnrichStore
    from spine.log import EventLog
    from tests.fakes import FakeSink
    from tests.enrich_helpers import put_enrichment
    fake = FakeSink()
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, fake)
    log = EventLog(db)
    put_enrichment(db, log, doc)
    log.close()
    capsys.readouterr()
    rc = main(["delete", doc, "--yes", "--config", str(cfg)])
    assert rc == 0
    assert "  main: deleted" in capsys.readouterr().out.splitlines()
    assert log_state(db, doc) == (0, True) and fake.deleted == [doc]
    store = EnrichStore(db)
    try:
        assert store.get(doc) is None                    # its enrichment is dropped too
    finally:
        store.close()


def test_cli_delete_failed_sink_rc2_then_rerun_resumes(tmp_path, monkeypatch, capsys):
    from spine import wiring
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FailingDeleteSink("knowledge"))
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert "  main: failed: HTTP 500" in out and out[-1] == f"re-run to finish: {doc}"
    assert log_state(db, doc) == (4, True)              # listed, its events kept
    (r,) = runs(db, 1)
    assert r.details["delete"] == {"chats": [{"document_id": doc, "purged": False,
                                              "sinks": {"main": "failed: HTTP 500"},
                                              "pending": ["main"]}]}

    fake = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: fake)
    assert main(["delete", doc, "--config", str(cfg)]) == 2          # preview of the retry
    assert "already deleted, will retry sink deletions" in capsys.readouterr().out
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    assert "  main: deleted" in capsys.readouterr().out.splitlines()
    assert fake.deleted == [doc] and log_state(db, doc) == (0, True)


def test_cli_delete_unknown_document_errors(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink())
    capsys.readouterr()
    assert main(["delete", "perplexity:nope", "--yes", "--config", str(cfg)]) == 2
    assert "unknown document: perplexity:nope" in capsys.readouterr().out
    assert log_state(db, doc) == (4, False)


def test_cli_delete_v1_database_errors(tmp_path, monkeypatch, capsys):
    import sqlite3
    from tests.fakes import FakeSink
    fake = FakeSink()
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, fake)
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
    assert log_state(db, doc) == (4, False)                          # all events, not listed


def test_cli_delete_without_sink_config_errors(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml="")
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert out.startswith("delete: no sink is defined") and "--ssot-only" in out
    assert log_state(db, doc) == (4, False)


def test_cli_delete_unknown_sink_name_errors(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink())
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "nope", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.startswith("delete: unknown --sink 'nope'")
    assert log_state(db, doc) == (4, False)


def test_cli_delete_with_sink_names_the_deleting_sinks_it_did_not_touch(tmp_path, monkeypatch,
                                                                         capsys):
    from spine import wiring
    from tests.fakes import FakeSink
    three = ONE_SINK + """
[hindsight.team]
url = "http://x"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"

[sinks.radar]
provider = "radar"
base_url = "http://x"
bank = "r"
"""
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=three)
    by_bank = {"knowledge": FakeSink(), "team": FakeSink(), "r": NoDeleteSink("r")}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        by_bank[resolved.config.bank]))
    hint = "not touched: team — re-run without --sink to delete there too"
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "main", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[-2:] == [hint, f"re-run to finish: {doc}"]   # the radar cannot delete: not named
    assert by_bank["knowledge"].deleted == [doc] and by_bank["team"].deleted == []
    assert log_state(db, doc) == (4, True)
    (r,) = runs(db, 1)
    assert r.details["delete"]["chats"][0]["pending"] == ["team"]

    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0      # every sink: no hint
    out = capsys.readouterr().out
    assert hint not in out and "re-run to finish" not in out
    assert by_bank["team"].deleted == [doc] and log_state(db, doc) == (0, True)
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "not touched: main — re-run without --sink to delete there too",
        f"re-run to finish: {doc}"]


def test_delete_names_an_untouched_sink_whose_config_would_not_resolve(tmp_path, monkeypatch,
                                                                       capsys):
    """The hint names the untouched sinks by their provider alone: one that would not resolve
    (an api_key file it cannot read) could still have the chat."""
    from tests.fakes import FakeSink
    unreadable_key = ONE_SINK + """
[hindsight.team]
url = "http://x"
token_file = "no-such-key"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
"""
    fake = FakeSink()
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, fake, sinks_toml=unreadable_key)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "main", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "not touched: team — re-run without --sink to delete there too",
        f"re-run to finish: {doc}"]
    assert fake.deleted == [doc] and log_state(db, doc) == (4, True)


def test_cli_delete_removes_the_chat_from_every_sink_and_forgets_approvals(tmp_path, monkeypatch,
                                                                            capsys):
    from spine import wiring
    from spine.approvals import Approval, ApprovalStore
    from tests.fakes import FakeSink
    two = ONE_SINK + """
[hindsight.team]
url = "http://x"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
approval = "manual"
"""
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=two)
    by_name = {"main": FakeSink("knowledge"), "team": FakeSink("team")}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        by_name[resolved.config.name]))
    store = ApprovalStore(db)
    store.set(Approval("team", doc, "approved", "cfp", "2026-06-06T00:00:00+00:00"))
    store.close()
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "  main: deleted" in out and "  team: deleted" in out
    assert by_name["main"].deleted == [doc] and by_name["team"].deleted == [doc]
    assert log_state(db, doc) == (0, True)
    store = ApprovalStore(db)
    try:
        assert store.get("team", doc) is None
    finally:
        store.close()


_TEAM = """
[hindsight.team]
url = "http://x"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
"""


def _with_lora(db):
    """Ingest LORA next to BASE into the SSOT of delete_setup; returns its document_id."""
    from spine.log import EventLog
    log = EventLog(db)
    try:
        before = set(log.document_ids())
        ingest_copy(LORA, source="perplexity", log=log, now="2026-06-07T00:00:00+00:00")
        (lora,) = set(log.document_ids()) - before
        return lora
    finally:
        log.close()


class _PullingSink:
    """A FakeSink with a pull hook that counts its calls (like a wiki)."""

    def __init__(self, namespace):
        from tests.fakes import FakeSink
        self.fake = FakeSink(namespace)
        self.namespace = namespace
        self.pulls = 0

    def pull(self):
        self.pulls += 1
        return ""

    def upsert(self, doc, *, async_=False):
        self.fake.upsert(doc, async_=async_)

    def delete(self, document_ids):
        self.fake.delete(document_ids)


def test_delete_several_chats_in_one_run(tmp_path, monkeypatch, capsys):
    from spine import wiring
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, None, sinks_toml=ONE_SINK + _TEAM)
    lora = _with_lora(db)
    by_name = {"main": _PullingSink("knowledge"), "team": _PullingSink("team")}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        by_name[resolved.config.name]))
    capsys.readouterr()
    assert main(["delete", doc, lora, doc, "--config", str(cfg)]) == 2        # the preview
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if line.startswith("document: ")] == [
        f"document: {doc}", f"document: {lora}"]                            # once each
    assert [line for line in out if line.startswith("sinks: ")] == ["sinks: main, team"]
    assert out[-1] == "re-run with --yes to delete"
    assert log_state(db, doc) == (4, False) and log_state(db, lora)[1] is False

    assert main(["delete", doc, lora, "--yes", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert f"{doc}: events_purged=4 branches=1" in out and "re-run to finish" not in "".join(out)
    assert [sink.pulls for sink in by_name.values()] == [1, 1]               # once per run
    for sink in by_name.values():
        assert sink.fake.deleted == [doc, lora]
    assert log_state(db, doc) == (0, True) and log_state(db, lora) == (0, True)
    (r,) = runs(db, 1)
    assert r.command == "delete" and r.rc == 0
    assert r.details["delete"] == {"chats": [
        {"document_id": d, "purged": True, "sinks": {"main": "deleted", "team": "deleted"},
         "pending": []} for d in (doc, lora)]}


def test_delete_unknown_id_among_several_touches_nothing(tmp_path, monkeypatch, capsys):
    from spine import wiring
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, None)
    lora = _with_lora(db)
    sink = _PullingSink("knowledge")
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: sink)
    capsys.readouterr()
    for flags in ([], ["--yes"]):
        assert main(["delete", doc, "perplexity:nope", lora, *flags, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.strip() == "delete: unknown document: perplexity:nope"
    assert sink.pulls == 0 and sink.fake.deleted == []
    assert log_state(db, doc) == (4, False) and log_state(db, lora)[1] is False


def test_delete_with_two_sinks_flags(tmp_path, monkeypatch, capsys):
    from spine import wiring
    from tests.fakes import FakeSink
    radar = '\n[sinks.radar]\nprovider = "radar"\nbase_url = "http://x"\nbank = "r"\n'
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, None, sinks_toml=ONE_SINK + _TEAM + radar)
    by_name = {"main": FakeSink("knowledge"), "team": FakeSink("team"), "radar": NoDeleteSink("r")}
    built = []

    def build(resolved, prepared):
        built.append(resolved.config.name)
        return by_name[resolved.config.name]

    monkeypatch.setattr(wiring, "build_sink", build)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "team", "--sink", "main",
                 "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert built == ["main", "team"]                     # in spine.toml's order; no radar
    assert "  main: deleted" in out and "  team: deleted" in out and "not touched" not in out
    assert by_name["main"].deleted == [doc] and by_name["team"].deleted == [doc]
    assert log_state(db, doc) == (0, True)       # the radar cannot delete: the chat is purged


def test_preview_with_sink_names_the_deleting_sinks_it_leaves_out(tmp_path, monkeypatch,
                                                                  capsys):
    """A --sink preview names the sinks that could delete but are left out (the radar cannot
    delete: not named), before its last line, which still asks for --yes."""
    from spine import wiring
    from tests.fakes import FakeSink
    radar = '\n[sinks.radar]\nprovider = "radar"\nbase_url = "http://x"\nbank = "r"\n'
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, None, sinks_toml=ONE_SINK + _TEAM + radar)
    by_name = {"main": FakeSink("knowledge"), "team": FakeSink("team"), "radar": NoDeleteSink("r")}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        by_name[resolved.config.name]))
    capsys.readouterr()
    assert main(["delete", doc, "--sink", "main", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "sinks: main",
        "not touched: team — the chats stay on the delete list until deleted there too",
        "re-run with --yes to delete"]
    assert main(["delete", doc, "--sink", "main", "--sink", "team", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[-2:] == ["sinks: main, team", "re-run with --yes to delete"]
    assert by_name["main"].deleted == [] and log_state(db, doc) == (4, False)


_KEYED = hindsight_sink("keyed", "keyed", 'token_file = "no-such-key"\n')


def test_preview_names_an_unreachable_sink(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    fake = FakeSink()
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, fake, sinks_toml=ONE_SINK + _KEYED)
    reason = (f"the token file {str(tmp_path / 'no-such-key')!r} cannot be read "
              f"(No such file or directory)")
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert f"sinks: main, keyed (cannot be reached: {reason})" in out
    assert out[-1] == "re-run with --yes to delete"

    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2     # nothing is touched
    assert capsys.readouterr().out.strip() == f"sink 'keyed': {reason}"
    assert fake.deleted == [] and log_state(db, doc) == (4, False)

    assert main(["delete", doc, "--yes", "--sink", "main", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[-2:] == ["not touched: keyed — re-run without --sink to delete there too",
                        f"re-run to finish: {doc}"]
    assert fake.deleted == [doc] and log_state(db, doc) == (4, True)
    (r,) = runs(db, 1)
    assert r.details["delete"] == {"chats": [{"document_id": doc, "purged": False,
                                              "sinks": {"main": "deleted"},
                                              "pending": ["keyed"]}]}


def test_ssot_only_without_sinks(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml="")
    capsys.readouterr()
    assert main(["delete", doc, "--ssot-only", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert "sinks: none (--ssot-only)" in out and log_state(db, doc) == (4, False)
    assert main(["delete", doc, "--yes", "--ssot-only", "--sink", "main",
                 "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "delete: no sink is defined; add a [sinks.<name>] to spine.toml (or pass --config)"]
    from spine.facts.store import Fact, FactStore
    with closing(FactStore(db)) as facts:          # a wiki's basket holds one of its facts
        facts.take("facts", [Fact(doc, "2026-11-30", "t", "port", "k", "1", "s", "confirmed",
                                  "observed")])
    assert main(["delete", doc, "--yes", "--ssot-only", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"{doc}: events_purged=4 branches=1"]
    assert log_state(db, doc) == (0, True)
    with closing(FactStore(db, readonly=True)) as facts:
        assert facts.unassigned("facts") == []
    (r,) = runs(db, 1)
    assert r.details["delete"] == {"chats": [{"document_id": doc, "purged": True, "sinks": {},
                                              "pending": []}]}


def test_ssot_only_refused_with_sinks(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink
    fake = FakeSink()
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, fake)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--ssot-only", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.strip() == (
        "delete: --ssot-only is only for an instance without sinks")
    assert fake.deleted == [] and log_state(db, doc) == (4, False)


def test_the_refusals_of_delete_say_their_codes(tmp_path, monkeypatch, capsys):
    """With SPINE_MESSAGES=json (the app) each refusal of `spine delete` follows the JSON line
    of its code: the line as it was."""
    import sqlite3
    from spine.messages import MESSAGES_ENV
    from tests.fakes import FakeSink
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink())
    bare = toml(tmp_path, f'db = "{db}"\n', name="bare.toml")
    monkeypatch.setenv(MESSAGES_ENV, "json")

    def said(*argv: str) -> str:
        capsys.readouterr()
        assert main(["delete", *argv]) == 2
        return capsys.readouterr().out

    assert_said(said(doc, "--ssot-only", "--config", str(cfg)), "delete.ssot_only_with_sinks",
                "delete: --ssot-only is only for an instance without sinks")
    assert_said(said(doc, "--config", str(bare)), "delete.no_sinks",
                "delete: no sink is defined; add every sink the chat was synced to in "
                "spine.toml (or pass --config) so it is deleted there too; an instance without "
                "sinks deletes with --ssot-only")
    for yes in ((), ("--yes",)):
        assert_said(said("perplexity:nope", *yes, "--config", str(cfg)), "chat.unknown",
                    "delete: unknown document: perplexity:nope")
    with closing(sqlite3.connect(str(db))) as con:
        con.execute("CREATE TRIGGER events_no_delete BEFORE DELETE ON events "
                    "BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;")
        con.commit()
    for yes in ((), ("--yes",)):
        assert_said(said(doc, *yes, "--config", str(cfg)), "delete.v1_database",
                    "delete: this SSOT still has the V1 append-only trigger; import it into a "
                    "fresh V2 database first")
    assert log_state(db, doc) == (4, False)


def test_cli_sync_holds_back_unapproved_chats_for_a_manual_sink_only(tmp_path, monkeypatch,
                                                                       capsys):
    from spine import wiring
    from spine.approvals import ApprovalGate, ApprovalStore
    from spine.log import EventLog
    from tests.fakes import FakeSink
    from spine.sink.cursor import CursorStore
    two = ONE_SINK + """
[hindsight.team]
url = "http://x"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
approval = "manual"
"""
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=two)
    by_name = {"main": FakeSink("knowledge"), "team": FakeSink("team")}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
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
    (r,) = runs(db)
    assert r.details["sinks"]["team"]["n_unapproved"] == 1
    assert r.details["sinks"]["main"]["n_unapproved"] == 0

    # An approval is kept per sink name; the retry list per (provider, bank).
    log, store, cursor = EventLog(db), ApprovalStore(db), CursorStore(db)
    ApprovalGate(log, store, "team").decide(doc, "approved", "2026-06-07T00:00:00+00:00")
    cursor.pending_add("hindsight", "team", doc)
    log.close(); store.close(); cursor.close()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(by_name["team"].docs) == {doc}


def test_cli_with_author_hands_the_instance_author_to_the_builder(tmp_path, monkeypatch):
    """`author` reaches only the with_author sink; the sink after it gets None, not a leftover.
    The real hindsight builder turns it into the author context."""
    from spine import wiring
    from spine.log import EventLog
    from spine.sink import SINK_BUILDERS
    from tests.fakes import FakeSink
    from spine.branches import enumerate_branches
    from spine.sink.render import author_context, render_branch
    team_first = 'author = "Ada Example"\n' + """
[hindsight.team]
url = "http://x"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
with_author = true
""" + ONE_SINK
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=team_first)
    authors, built = {}, {}

    def fake_build(resolved, prepared):
        authors[resolved.config.name] = resolved.author
        # The real builder; nothing is ever posted to it.
        built[resolved.config.name] = SINK_BUILDERS[resolved.config.provider](resolved, prepared)
        return FakeSink(resolved.config.bank)

    monkeypatch.setattr(wiring, "build_sink", fake_build)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert authors == {"team": "Ada Example", "main": None}
    log = EventLog(db)
    events = log.events_for_document(doc)
    log.close()
    (branch,) = enumerate_branches(events)
    plain = render_branch(branch)
    (team,) = built["team"].render_chat(doc, events)
    assert team.context == author_context("Ada Example", plain.context)
    assert built["main"].render_chat(doc, events) == [plain]


def test_cli_docs_lists_matching_chats(tmp_path, capsys):
    from spine.log import EventLog

    db = tmp_path / "docs.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (base_doc,) = log.document_ids()
    ingest_copy(LORA, source="perplexity", log=log, now="2026-06-07T00:00:00+00:00")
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


def test_docs_titles_a_claude_code_chat_by_its_operator_text(tmp_path, capsys):
    """Claude Code puts injected notices in front of the operator's first message; the title is
    the text after them."""
    import json

    sid = "00000025-0000-0000-0000-000000000000"
    records = [
        {"type": "user", "sessionId": sid, "uuid": "u1", "parentUuid": None,
         "timestamp": "2026-06-05T10:00:00.000Z",
         "message": {"role": "user", "content": REMINDERS + "Mach einen Plan"}},
        {"type": "assistant", "sessionId": sid, "uuid": "a1", "parentUuid": "u1",
         "timestamp": "2026-06-05T10:00:01.000Z",
         "message": {"role": "assistant", "content": "Gern."}},
    ]
    chat = tmp_path / f"{sid}.jsonl"
    chat.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    db = tmp_path / "db"
    assert main(["ingest", str(chat), "--source", "claude-code", "--db", str(db)]) == 0
    capsys.readouterr()

    assert main(["docs", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    (line,) = out.splitlines()
    assert line.endswith("  Mach einen Plan")
    assert "<system-reminder" not in out


# --- run log ------------------------------------------------------------------------------------

_INGEST_COUNTS = {f.name for f in fields(IngestSummary)}
_SINK_COUNTS = {f.name for f in fields(SyncSummary)}


def test_cli_run_records_exactly_one_entry_with_ingest_and_sink_counts(tmp_path, monkeypatch):
    from spine import wiring
    from spine.log import EventLog
    from tests.fakes import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: fake)
    cfg = toml(tmp_path, f'db = "{db}"\n\n[[sources]]\npath = "{gpt_dir}"\n'
                         f'format = "chatgpt"\n' + ONE_SINK)

    assert main(["run", "--config", str(cfg)]) == 0

    (r,) = runs(db)                        # run syncs internally, yet there is one entry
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
    assert counts["n_items"] == fake.calls == 1
    assert (counts["n_failed"], counts["finish_error"]) == (0, None)


def test_cli_failed_command_is_recorded_with_rc_2(tmp_path, monkeypatch):
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FailingDeleteSink("knowledge"))
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    (r,) = runs(db)
    assert (r.command, r.rc) == ("delete", 2) and r.finished_at is not None
    assert r.details == {"delete": {"chats": [{"document_id": doc, "purged": False,
                                               "sinks": {"main": "failed: HTTP 500"},
                                               "pending": ["main"]}]}}

    # A sink that cannot be resolved is recorded with the message the CLI prints.
    keyless = toml(tmp_path, f'db = "{db}"\n' + hindsight_sink(conn='token_file = "none.key"\n'),
                   name="keyless.toml")
    assert main(["sync", "--config", str(keyless)]) == 2
    r = runs(db)[0]
    assert (r.command, r.rc) == ("sync", 2)
    assert r.details == {"sinks": {"main": {"error": (
        f"sink 'main': the token file {str(tmp_path / 'none.key')!r} cannot be read "
        f"(No such file or directory)")}}}


def test_cli_command_that_raises_is_recorded_with_rc_1(tmp_path, monkeypatch):
    import pytest
    from spine import wiring

    def _boom(resolved, prepared):
        raise RuntimeError("boom")

    monkeypatch.setattr(wiring, "build_sink", _boom)
    db = tmp_path / "t.db"
    cfg = toml(tmp_path, f'db = "{db}"\n' + ONE_SINK)
    with pytest.raises(RuntimeError):
        main(["sync", "--config", str(cfg)])
    (r,) = runs(db)
    assert (r.command, r.rc) == ("sync", 1) and r.finished_at is not None
    assert r.details == {"error": "RuntimeError: boom"}


def test_cli_stats_prints_last_run(tmp_path, monkeypatch, capsys):
    from spine import wiring
    from spine.log import EventLog
    from tests.fakes import FakeSink

    db = tmp_path / "s.db"
    EventLog(db).close()                                    # a database without the run log
    assert main(["stats", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "last_run: none"

    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: FakeSink())
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 0
    assert main(["sync", "--config", str(toml(tmp_path, f'db = "{db}"\n' + ONE_SINK))]) == 0
    sync, ingest = runs(db)
    assert (ingest.command, ingest.rc, ingest.details["ingest"]["n_new"]) == ("ingest", 0, 4)
    assert (sync.command, sync.rc) == ("sync", 0)
    assert sync.details == {"sinks": {"main": {
        "n_new_events": 4, "n_conversations": 1, "n_items": 1, "n_deferred": 0,
        "n_excluded": 0, "n_unapproved": 0, "n_synced": None, "n_failed": 0, "failed": [],
        "skipped": [], "n_waiting": {}, "warnings": [], "finish_error": None, "finish": None}}}

    capsys.readouterr()
    assert main(["stats", "--db", str(db)]) == 0           # stats itself is not recorded
    assert capsys.readouterr().out.splitlines()[-1] == f"last_run: sync {sync.started_at} rc=0"
    assert len(runs(db)) == 2


def test_cli_stats_marks_a_delete_preview(tmp_path, monkeypatch, capsys):
    from tests.fakes import FakeSink

    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink())
    assert main(["delete", doc, "--config", str(cfg)]) == 2           # a preview ends with rc 2
    capsys.readouterr()
    assert main(["stats", "--db", str(db)]) == 0
    preview = runs(db)[0]
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"last_run: delete {preview.started_at} rc=2 (preview)")

    # A preview that fails is a failure, not a preview.
    assert main(["delete", "perplexity:nope", "--config", str(cfg)]) == 2
    failed = runs(db)[0]
    error = "delete: unknown document: perplexity:nope"
    assert failed.details == {"error": error, "messages": {error: [
        {"code": "chat.unknown", "params": {"document_id": "perplexity:nope"}}]}}
    capsys.readouterr()
    assert main(["stats", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"last_run: delete {failed.started_at} rc=2")


def test_cli_fan_out_sync_records_an_unresolvable_sink_and_counts_the_other(tmp_path, monkeypatch):
    from tests.fakes import FakeSink

    db, doc, _ = delete_setup(tmp_path, monkeypatch, FakeSink())
    cfg = toml(tmp_path, f'db = "{db}"\n' + ONE_SINK + """
[hindsight.broken]
url = "http://x"
token_file = "no-such-key"
[sinks.broken]
provider = "hindsight"
hindsight = "broken"
bank = "other"
""", name="fanout.toml")
    assert main(["sync", "--config", str(cfg)]) == 2
    (r,) = runs(db)
    assert set(r.details) == {"sinks"}                     # no top-level error: per sink only
    assert r.details["sinks"]["broken"] == {
        "error": f"sink 'broken': the token file {str(tmp_path / 'no-such-key')!r} cannot be "
                 f"read (No such file or directory)"}
    assert set(r.details["sinks"]["main"]) == _SINK_COUNTS
    assert r.details["sinks"]["main"]["n_items"] == 1


def _stale_tag_setup(tmp_path, monkeypatch):
    """An SSOT with one chat enriched under "ai", a config whose sink "med" filters on the tag
    "Medical" in no tag list and whose sink "main" has no filter, FakeSinks for both by bank:
    (db, cfg, sinks)."""
    from spine import wiring
    from tests.fakes import FakeSink

    db = _ingest_one(tmp_path)
    enrich_now(db, ("ai",))
    cfg = toml(tmp_path, f'db = "{db}"\n' + """
[hindsight.med]
url = "http://x"
[sinks.med]
provider = "hindsight"
hindsight = "med"
bank = "med"
tags = ["Medical"]
[hindsight.main]
url = "http://x"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"
""" + enrich_block(tmp_path, tags="ai\nhomelab\n"))
    sinks = {}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        sinks.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    return db, cfg, sinks


def test_sync_warns_on_a_stale_tag_and_still_runs(tmp_path, monkeypatch, capsys):
    """A tags filter naming a tag in no tag list (an old `tags = ["Medical"]` after the
    switch to tags, a tag a team removed from its list) is a warning, not the sink's error:
    the sink runs and filters as written, the sync ends with rc 2."""
    from spine.sink.cursor import CursorStore

    db, cfg, sinks = _stale_tag_setup(tmp_path, monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    warning = "  WARNING: sink 'med': tags filter names tag(s) in no tag list: Medical"
    assert out.count(warning) == 1
    assert out.index(warning) == out.index("--- sink: med ---") + 1
    assert not [line for line in out if "error" in line.lower()]
    cur = CursorStore(db)
    assert cur.get("hindsight", "med") == 4                # the filtered sink ran
    cur.close()
    assert sinks["med"].docs == {}                         # ... and filtered as written
    assert sinks["knowledge"].calls == 1                   # main synced
    r = runs(db)[0]
    assert (r.command, r.rc, set(r.details)) == ("sync", 2, {"sinks", "warnings", "messages"})
    assert r.details["warnings"] == [warning.strip().removeprefix("WARNING: ")]  # app counts it
    med = r.details["sinks"]["med"]
    assert (med["stale_tags"], med["n_items"], med["n_excluded"]) == (["Medical"], 0, 1)
    assert "stale_tags" not in r.details["sinks"]["main"]
    assert r.details["sinks"]["main"]["n_items"] == 1


def test_run_record_keeps_the_codes_of_its_texts(tmp_path, monkeypatch, capsys):
    """The run record keeps the code of each coded text it holds (details["messages"]: text ->
    its messages), so the app can show the stale-tags warning in its language; the app (with
    SPINE_MESSAGES=json) gets the warning's JSON line right before its WARNING line."""
    from spine.messages import MESSAGES_ENV

    db, cfg, _ = _stale_tag_setup(tmp_path, monkeypatch)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    details = runs(db)[0].details
    (warning,) = details["warnings"]
    assert details["messages"] == {warning: [{"code": "tags.sink.stale_tags",
                                              "params": {"name": "med", "tags": "Medical"}}]}
    assert_said(out, "tags.sink.stale_tags", f"  WARNING: {warning}")


def test_cli_missing_tag_list_skips_only_the_filter_sinks(tmp_path, monkeypatch, capsys):
    """The tag list is missing, then invalid. Only the sink with a tags filter
    needs it: it reports the error and is skipped (rc 2). The real Hindsight sink, which only
    uses tags, still runs and parks the chat; the radar, which needs nothing, delivers."""
    from spine import wiring
    from spine.sink import SINK_BUILDERS
    from tests.fakes import FakeSink

    db, doc, _ = delete_setup(tmp_path, monkeypatch, FakeSink())
    radar = FakeSink()                 # needs nothing; the real HindsightSink uses tags
    filtered = FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        radar if resolved.config.provider == "radar" else filtered if resolved.config.name == "med"
        else SINK_BUILDERS[resolved.config.provider](resolved, prepared)))
    posted = hindsight_posts(monkeypatch)
    cfg = toml(tmp_path, f'db = "{db}"\n' + ONE_SINK + """
[hindsight.med]
url = "http://x"
[sinks.med]
provider = "hindsight"
hindsight = "med"
bank = "med"
tags = ["medical"]

[sinks.radar]
provider = "radar"
base_url = "http://x"
bank = "r"

[enrich]
base_url = "http://x"
model = "m"
tags = "does-not-exist.txt"
""", name="missing-tags.toml")
    missing = cfg.resolve().parent / "does-not-exist.txt"     # anchored at the config's folder
    msg = (f"sink 'med': the [enrich] tag list {str(missing)!r} cannot be read "
           f"(No such file or directory)")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert out.splitlines().count(msg) == 1 and "Traceback" not in out
    assert filtered.calls == 0                             # the filter sink was skipped
    assert posted == []                                    # Hindsight waits for the enrichment
    assert radar.calls == 1                                # the radar still ran
    (r,) = runs(db)
    assert (r.command, r.rc) == ("sync", 2)
    assert set(r.details) == {"sinks", "messages"}         # the sink's error is coded
    assert r.details["sinks"]["med"] == {"error": msg}
    assert r.details["sinks"]["main"]["n_deferred"] == 1   # parked, not an error
    assert "error" not in r.details["sinks"]["main"]
    assert set(r.details["sinks"]["radar"]) == _SINK_COUNTS

    missing.write_text("Medical\n", encoding="utf-8")      # now readable, but invalid
    assert main(["sync", "--config", str(cfg)]) == 2
    msg = (f"sink 'med': the [enrich] tag list is invalid: {missing}:1: tag 'Medical' is not "
           f"a lowercase slug (a-z, 0-9, '-')")
    assert msg in capsys.readouterr().out.splitlines()
    assert runs(db)[0].details["sinks"]["med"] == {"error": msg}
    assert filtered.calls == 0 and posted == []
    # The app (SPINE_MESSAGES=json) gets the error's code just before it, the one of the list
    # that cannot be read as well.
    from spine.messages import MESSAGES_ENV
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["sync", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.own.invalid", msg)
    missing.unlink()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.own.unreadable",
                f"sink 'med': the [enrich] tag list {str(missing)!r} cannot be read "
                f"(No such file or directory)")


class _FailingUpsertSink:
    namespace = "knowledge"

    def upsert(self, doc, *, async_=False):
        raise RuntimeError("HTTP 500")


def test_cli_sync_records_failed_documents_and_warnings(tmp_path, monkeypatch):
    from spine import wiring
    from tests.fakes import FakeSink

    db, doc, cfg = delete_setup(tmp_path, monkeypatch, _FailingUpsertSink())
    assert main(["sync", "--config", str(cfg)]) == 2
    counts = runs(db)[0].details["sinks"]["main"]
    assert (counts["n_failed"], counts["failed"]) == (1, [[doc, "HTTP 500"]])
    assert counts["warnings"] == []

    # Behind a tags filter with nothing enriched yet, the chat is deferred and the run warns.
    cfg = toml(tmp_path, f'db = "{db}"\n' + hindsight_sink("med", "k") + 'tags = ["medical"]\n'
                         + enrich_block(tmp_path), name="routed.toml")
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: FakeSink())
    assert main(["sync", "--config", str(cfg)]) == 0     # all deferred + warned, not a failure
    counts = runs(db)[0].details["sinks"]["med"]
    assert (counts["n_deferred"], counts["failed"]) == (1, [])
    assert counts["warnings"] == [_WAITING_WARNING.removeprefix("  WARNING: ")]
    assert counts["n_waiting"] == {"enrichment": 1}


def test_cli_delete_preview_and_unknown_chat_are_recorded(tmp_path, monkeypatch):
    from tests.fakes import FakeSink

    db, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink())
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    r = runs(db)[0]
    assert (r.command, r.rc) == ("delete", 2)
    assert r.details == {"delete": {"document_ids": [doc], "preview": True}}

    assert main(["delete", "perplexity:nope", "--yes", "--config", str(cfg)]) == 2
    r = runs(db)[0]
    assert (r.command, r.rc) == ("delete", 2)
    error = "delete: unknown document: perplexity:nope"
    assert r.details == {"error": error, "messages": {error: [
        {"code": "chat.unknown", "params": {"document_id": "perplexity:nope"}}]}}


def test_cli_ingest_errors_are_recorded(tmp_path, monkeypatch):
    from spine import wiring
    from tests.fakes import FakeChatClient

    db = tmp_path / "e.db"
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    assert main(["ingest", str(bad), "--source", "perplexity", "--db", str(db), "--strict"]) == 2
    r = runs(db)[0]
    assert r.details["error"].startswith(f"strict abort [perplexity {bad}]: ")
    assert r.details["ingest"]["n_new"] == 0               # counts of the entries before the abort

    monkeypatch.setattr(wiring, "build_llm_client",
                        lambda cfg: FakeChatClient([RuntimeError("LLM down")]))
    cfg = toml(tmp_path, f'db = "{db}"\n' + enrich_block(tmp_path))
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--enrich",
                 "--config", str(cfg)]) == 2
    r = runs(db)[0]
    (doc,) = [d for d, _ in r.details["enrich"]["failed"]]
    assert r.details["enrich"]["failed"] == [[doc, "LLM down"]]
    assert (r.details["enrich"]["n_failed"], r.details["ingest"]["n_new"]) == (1, 4)


# --- every [sinks.<name>] names its provider ---------------------------------------------------

def test_run_checks_the_sink_selection_before_it_reads_anything_in(tmp_path, capsys):
    """Every error of the sink selection stops `run` (rc 2, `run: …`) before it reads anything
    in: an unknown --sink (and no sink at all:
    test_sync_and_run_refuse_a_config_without_a_sink)."""
    db = tmp_path / "k.db"
    head = (f'db = "{db}"\n[[sources]]\npath = "{copy_to(tmp_path, FIX, "in")}"\n'
            'format = "perplexity"\n')
    one = toml(tmp_path, head + ONE_SINK)
    capsys.readouterr()
    assert main(["run", "--sink", "nope", "--config", str(one)]) == 2
    assert capsys.readouterr().out.splitlines() == ["run: unknown --sink 'nope'; defined: main"]
    assert main(["stats", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("count=0 ")       # nothing read in


def test_a_sink_without_its_bank_in_spine_toml_stops_every_command(tmp_path, monkeypatch,
                                                                    capsys):
    """A hindsight or radar sink names its server and bank: nothing gives them at run time,
    so spine.toml without one is an error that stops every command, also one that never reaches
    the sink."""
    from tests.fakes import FakeSink
    _, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml="""
[hindsight.main]
url = "http://x"
[sinks.main]
provider = "hindsight"
hindsight = "main"
approval = "manual"
""")
    line = "config error: [sinks.main]: provider 'hindsight' needs bank"
    capsys.readouterr()
    for argv in (["sync"], ["delete", doc, "--yes"], ["approvals", "--sink", "main"],
                 ["stats"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [line]


def test_include_untagged_without_tags_in_spine_toml_stops_every_command(tmp_path, monkeypatch,
                                                                        capsys):
    """A sink with include_untagged = true and no tags is an error of spine.toml: every
    command stops with it, also one that never reaches the sink."""
    from tests.fakes import FakeSink
    _, doc, cfg = delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=ONE_SINK + """
approval = "manual"
include_untagged = true
""")
    line = "config error: [sinks.main]: include_untagged needs a tags filter (tags)"
    capsys.readouterr()
    for argv in (["sync"], ["delete", doc, "--yes"], ["approvals", "--sink", "main"],
                 ["stats"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [line]


@pytest.mark.parametrize("argv", [["stats"], ["docs"], ["sync"]])
def test_cli_a_sink_config_error_stops_every_command(tmp_path, capsys, argv):
    """A sink without a provider, or with a key its provider does not take, is an error of
    spine.toml: every command stops with it (rc 2), also one that never reaches a sink."""
    db = tmp_path / "k.db"
    cfg = toml(tmp_path, f'db = "{db}"\n[sinks.main]\nbase_url = "http://x"\n'
                         f'bank = "k"\n')
    capsys.readouterr()
    assert main([*argv, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "config error: [sinks.main] needs a provider; valid: hindsight, radar, wiki"]
    cfg = toml(tmp_path, f'db = "{db}"\nauthor = "Ada Example"\n[sinks.news]\n'
                         f'provider = "radar"\nbase_url = "http://x"\nbank = "radar"\n'
                         f'with_author = true\n', name="radar.toml")
    assert main([*argv, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "config error: [sinks.news]: not taken by provider 'radar': with_author; valid: "
        "api_key_env, api_key_file, approval, bank, base_url, include_untagged, provider, tags, "
        "timeout"]


# --- a database the command cannot use ----------------------------------------------------------

_EVERY_COMMAND = [["ingest"], ["export", "out.jsonl"], ["import", "dump.jsonl"], ["stats"],
                  ["sync"], ["run"], ["enrich"], ["delete", "x:y"], ["approvals", "--sink", "s"],
                  ["approve", "x:y", "--sink", "s"], ["reject", "x:y", "--sink", "s"],
                  ["wiki", "regen"], ["docs"]]

# approvals/approve/reject check the config before they open the database.
_MANUAL_SINK = """
[hindsight.s]
url = "http://x"
[sinks.s]
provider = "hindsight"
hindsight = "s"
bank = "s"
approval = "manual"
"""


@pytest.mark.parametrize("argv", _EVERY_COMMAND, ids=lambda a: a[0])
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_a_db_that_is_no_database_stops_every_command(tmp_path, monkeypatch, capsys, argv,
                                                      kind):
    """One line, rc 2, and the database left as it was (no -wal, -shm,
    journal, run record)."""
    monkeypatch.chdir(tmp_path)
    toml(tmp_path, _MANUAL_SINK)
    (tmp_path / "dump.jsonl").write_text("", encoding="utf-8")     # import reads it first
    db = tmp_path / "x.db"
    if kind == "file":
        db.write_text("not a database\n", encoding="utf-8")
    else:
        db.mkdir()
    before = sorted(p.name for p in tmp_path.iterdir())
    content = db.read_bytes() if kind == "file" else None
    assert main([*argv, "--db", str(db)]) == 2
    if kind == "file":
        expected = f"cannot use the database {db}: file is not a database"
    else:
        expected = f"cannot use the database {db}: is a folder"
    assert capsys.readouterr().out.splitlines() == [expected]
    # With SPINE_MESSAGES=json (the app) the line follows the JSON line of its code.
    from spine.messages import MESSAGES_ENV
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main([*argv, "--db", str(db)]) == 2
    assert_said(capsys.readouterr().out,
                "database.unusable" if kind == "file" else "database.folder", expected)
    monkeypatch.delenv(MESSAGES_ENV)
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    if kind == "file":
        assert db.read_bytes() == content
    else:
        assert list(db.iterdir()) == []


_A_COPY = "<a copy of BASE>"
_RECORDED = [["ingest", _A_COPY, "--source", "perplexity"], ["sync"], ["run"], ["enrich"],
             ["delete", "x:y"], ["wiki", "regen"]]


@needs_an_unlistable_folder                       # root writes a read-only file anyway
@pytest.mark.parametrize("argv", _RECORDED, ids=lambda a: a[0])
def test_a_read_only_database_stops_every_recorded_command(tmp_path, monkeypatch, capsys, argv):
    monkeypatch.chdir(tmp_path)                    # no ./spine.toml
    db = tmp_path / "ro.db"
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 0
    db.chmod(0o444)
    argv = [str(copy_to(tmp_path, BASE)) if a == _A_COPY else a for a in argv]
    capsys.readouterr()
    try:
        assert main([*argv, "--db", str(db)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f"cannot use the database {db}: attempt to write a readonly database"]
    finally:
        db.chmod(0o644)


def test_a_database_error_mid_command_is_one_line_and_recorded(tmp_path, monkeypatch, capsys):
    import sqlite3
    from spine.log import EventLog

    def locked(self, events):
        raise sqlite3.OperationalError("database is locked")

    db = tmp_path / "db"
    monkeypatch.setattr(EventLog, "append", locked)
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 2
    line = f"cannot use the database {db}: database is locked"
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == line and out.count(line) == 1
    monkeypatch.undo()
    run = runs(db)[0]
    assert (run.command, run.rc) == ("ingest", 2) and run.finished_at is not None
    assert run.details["error"] == line


@pytest.mark.parametrize("error", ["ProgrammingError", "IntegrityError", "InterfaceError"])
def test_a_database_bug_is_no_unusable_database(tmp_path, monkeypatch, error):
    """A closed connection, a constraint or a bad parameter is a bug, not a database the command
    cannot use: it raises (rc 1, traceback) and the run says so."""
    import sqlite3
    from spine.log import EventLog

    exc_type = getattr(sqlite3, error)

    def bug(*args, **kwargs):
        raise exc_type("bug")

    db = tmp_path / "db"
    monkeypatch.setattr(EventLog, "append", bug)
    with pytest.raises(exc_type):
        main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--db", str(db)])
    monkeypatch.setattr(EventLog, "stats", bug)
    with pytest.raises(exc_type):                       # a command without a run record too
        main(["stats", "--db", str(db)])
    monkeypatch.undo()
    run = runs(db)[0]
    assert (run.command, run.rc) == ("ingest", 1) and run.details["error"] == f"{error}: bug"


def test_a_db_below_a_file_is_one_line(tmp_path, capsys):
    (tmp_path / "f").write_text("x", encoding="utf-8")
    db = tmp_path / "f" / "sub.db"
    # ingest makes the folder of its database; stats opens it read-only.
    for argv, why in (
            (["stats"], "unable to open database file"),
            (["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity"],
             f"[Errno 17] File exists: '{tmp_path / 'f'}'")):
        assert main([*argv, "--db", str(db)]) == 2
        assert capsys.readouterr().out.splitlines() == [f"cannot use the database {db}: {why}"]


@needs_an_unlistable_folder
def test_a_db_in_a_folder_that_cannot_be_searched_is_one_line(tmp_path, capsys):
    """Telling whether the database is a folder must not raise itself."""
    with unlistable_folder(tmp_path) as folder:
        db = folder / "x.db"
        assert main(["stats", "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"cannot use the database {db}: unable to open database file"]


def test_the_run_s_own_error_wins_over_one_while_recording_it(tmp_path, monkeypatch, capsys):
    import sqlite3
    from spine import wiring
    from spine.log import EventLog
    from spine.runlog import RunLog

    def fails(message):
        def fail(*args, **kwargs):
            raise sqlite3.OperationalError(message)
        return fail

    def boom(resolved, prepared):
        raise RuntimeError("boom")

    db = tmp_path / "db"
    monkeypatch.setattr(RunLog, "finish", fails("disk I/O error"))
    # The run went through: the record's error ends it.
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"cannot use the database {db}: disk I/O error")
    # The run failed on the database: its error, once.
    monkeypatch.setattr(EventLog, "append", fails("database is locked"))
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"cannot use the database {db}: database is locked")
    # Any other exception goes on as it is.
    monkeypatch.setattr(wiring, "build_sink", boom)
    with pytest.raises(RuntimeError, match="boom"):
        main(["sync", "--config", str(toml(tmp_path, f'db = "{db}"\n' + ONE_SINK))])


# -- spine check -------------------------------------------------------------------------------

def test_check_prints_a_line_per_check_and_ends_with_rc_2_on_a_failure(tmp_path, monkeypatch,
                                                                      capsys):
    from tests.cli_helpers import fake_bank
    fake_bank(monkeypatch)
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "knowledge" / "spine.db"
    cfg = toml(tmp_path, '[[sources]]\npath = "nope"\nformat = "perplexity"\n' + ONE_SINK)
    assert main(["check", "--config", str(cfg), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "ok    db: not created yet; the first run creates it",
        "fail  source perplexity nope: missing",
        "skip  [enrich]: no [enrich] (non-LLM mode)",
        "warn  sink 'main': bank knowledge does not exist yet: the first delivery creates it with "
        "Hindsight's default settings (no missions, entity labels or directives); import its "
        "template first, or set create_bank = false",
        "1 problem(s)"]
    assert not db.parent.exists()


def test_check_prints_each_line_as_its_check_ends(tmp_path, monkeypatch, capsys):
    # The app shows the output live: a probe may take PROBE_TIMEOUT.
    from spine import wiring
    from tests.cli_helpers import enrich_block

    from spine.enrich.llm import Completion

    class Client:
        def probe(self):
            seen.append(capsys.readouterr().out)
            return "reachable"

        def complete(self, messages, response_format):
            return Completion("OK", "stop", 5, 1)

    seen = []
    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: Client())
    cfg = toml(tmp_path, enrich_block(tmp_path))
    assert main(["check", "--config", str(cfg), "--db", str(tmp_path / "d.db")]) == 0
    assert seen == ["ok    db: not created yet; the first run creates it\n"
                    "skip  sources: no [[sources]] in spine.toml\n"
                    "ok    tags: 4 tags (own 4)\n"]
    assert capsys.readouterr().out.splitlines() == [
        "ok    [enrich]: reachable; answers directly", "skip  sinks: no sink in spine.toml",
        "all checks passed"]


@pytest.mark.parametrize("a_way_works, extra, setting", [
    # A way works: the way and its piece of extra_body, the model's name as it is.
    (True, 'model = "Qwen3 – 32B"\n',
     'thinking-setting: {"model":"Qwen3 – 32B","way":"chat_template_kwargs.enable_thinking",'
     '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}'),
    # None works: the limit to set.
    (False, 'model = "m"\n', 'thinking-setting: {"model":"m","max_output_tokens":16384}'),
])
def test_check_prints_the_thinking_setting_after_its_line(tmp_path, monkeypatch, capsys,
                                                          a_way_works, extra, setting):
    # The app reads the line after `spine check --enrich` (spine.enrich.thinking.THINKING_LINE).
    from spine import wiring
    from spine.enrich.llm import Completion
    from tests.cli_helpers import enrich_block

    class Client:
        def __init__(self, cfg):
            self.off = cfg.extra_body.get("chat_template_kwargs", {}).get("enable_thinking")

        def probe(self):
            return "reachable"

        def complete(self, messages, response_format):
            if self.off is False and a_way_works:
                return Completion("OK", "stop", 5, 1)
            return Completion("", "length", 5, 64)

    monkeypatch.setattr(wiring, "build_llm_client", Client)
    cfg = toml(tmp_path, enrich_block(tmp_path).replace('model = "m"\n', extra))
    assert main(["check", "--config", str(cfg), "--db", str(tmp_path / "d.db"), "--enrich"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "ok    tags: 4 tags (own 4)"
    assert out[1].startswith("warn  [enrich]: reachable; thinks first")
    assert out[2:] == [setting, "all checks passed"]


def test_check_prints_no_thinking_setting_without_one(tmp_path, monkeypatch, capsys):
    from spine import wiring
    from spine.enrich.llm import Completion
    from tests.cli_helpers import enrich_block

    class Client:
        def probe(self):
            return "reachable"

        def complete(self, messages, response_format):
            return Completion("", "length", 5, 64)

    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: Client())
    cfg = toml(tmp_path, enrich_block(tmp_path) + "max_output_tokens = 16384\n")
    assert main(["check", "--config", str(cfg), "--db", str(tmp_path / "d.db"), "--enrich"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ok    tags: 4 tags (own 4)",
        "warn  [enrich]: reachable; thinks first and no known way turns it off",
        "all checks passed"]


def _message_lines(out: str) -> list[str]:
    """The lines of `out` with each coded message's JSON line (SPINE_MESSAGES=json) as its
    code in brackets: `[code]`."""
    from spine.messages import parse_line
    return [f"[{message.code}]" if (message := parse_line(line)) else line
            for line in out.splitlines()]


@pytest.mark.parametrize("answers, code", [("OK", "check.thinking.direct"),
                                           ("", "check.thinking.forced")])
def test_check_with_messages_puts_the_code_before_its_line(tmp_path, monkeypatch, capsys,
                                                           answers, code):
    # The app (SPINE_MESSAGES=json) gets the code of the [enrich] line just before it; without
    # the variable the output is the same but for that line.
    from spine import wiring
    from spine.enrich.llm import Completion
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import enrich_block

    class Client:
        def probe(self):
            return "reachable"

        def complete(self, messages, response_format):
            return Completion(answers, "stop" if answers else "length", 5, 1)

    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: Client())
    cfg = toml(tmp_path, enrich_block(tmp_path) + "max_output_tokens = 16384\n")
    argv = ["check", "--config", str(cfg), "--db", str(tmp_path / "d.db"), "--enrich"]
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    main(argv)
    plain = capsys.readouterr().out.splitlines()
    monkeypatch.setenv(MESSAGES_ENV, "json")
    main(argv)
    coded = _message_lines(capsys.readouterr().out)
    enrich_line = next(line for line in plain if "  [enrich]: " in line)
    assert coded == [*plain[:plain.index(enrich_line)], f"[{code}]",
                     *plain[plain.index(enrich_line):]]


def test_check_of_a_wiki_without_working_copy_names_the_code(tmp_path, monkeypatch, capsys):
    from spine.messages import MESSAGES_ENV
    cfg = toml(tmp_path, AUTHOR_LINE + WIKI)
    argv = ["check", "--config", str(cfg), "--db", str(tmp_path / "d.db"), "--sink", "wiki"]
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(argv) == 2
    assert _message_lines(capsys.readouterr().out) == [
        "[wiki.no_working_copy]",
        f"fail  sink 'wiki': wiki repo {tmp_path / 'wiki'} does not exist (run spine wiki init)",
        "1 problem(s)"]


def test_check_of_the_tag_lists_names_the_codes(tmp_path, monkeypatch, capsys):
    # The app (SPINE_MESSAGES=json) gets the code of each tag list's message before the line
    # that carries it: the home wiki without its working copy and a side wiki's list that cannot
    # be read (the tags line warns, among other warnings), then the home wiki's list that
    # cannot be read or is invalid and the own list that cannot be read (the tags line and the
    # [enrich] line fail).
    from spine import wiring
    from spine.enrich.llm import Completion
    from spine.messages import MESSAGES_ENV, parse_line
    from tests.cli_helpers import enrich_block

    class Client:
        def probe(self):
            return "reachable"

        def complete(self, messages, response_format):
            return Completion("OK", "stop", 5, 1)

    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: Client())
    (tmp_path / "team" / "_meta" / "tags.txt").mkdir(parents=True)      # unreadable: a folder
    cfg = toml(tmp_path, AUTHOR_LINE + ONE_SINK + 'tags = ["nope"]\n' + WIKI + 'home = true\n'
               + '[sinks.team]\nprovider = "wiki"\nrepo = "team"\n'
               + enrich_block(tmp_path))
    argv = ["check", "--config", str(cfg), "--db", str(tmp_path / "d.db"), "--enrich"]
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(argv) == 0
    out = capsys.readouterr().out
    [tags] = [line for line in out.splitlines() if line.startswith("warn  tags: ")]
    assert tags.endswith("; sink 'wiki': no working copy (run spine wiki init); its tags are "
                         "left out; sink 'team': its tag list _meta/tags.txt cannot be read "
                         "(Is a directory); its tags are left out; sink 'main': tags filter "
                         "names tag(s) in no tag list: nope")
    assert_said(out, "tags.sink.stale_tags", tags)
    lines = out.splitlines()
    assert parse_line(lines[lines.index(tags) - 2]).code == "tags.side.unreadable"
    assert parse_line(lines[lines.index(tags) - 3]).code == "tags.sink.no_copy"
    # The home wiki's list that cannot be read, then is invalid: the error (no tags left out).
    home_list = tmp_path / "wiki" / "_meta" / "tags.txt"
    home_list.mkdir(parents=True)
    assert main(argv) == 2
    error = "sink 'wiki': its tag list _meta/tags.txt cannot be read (Is a directory)"
    assert_said(capsys.readouterr().out, "tags.sink.unreadable", f"fail  tags: {error}")
    home_list.rmdir()
    home_list.write_text("Not A Slug\n", encoding="utf-8")
    assert main(argv) == 2
    error = (f"sink 'wiki': its tag list _meta/tags.txt is invalid: {home_list}:1: tag "
             f"'Not A Slug' is not a lowercase slug (a-z, 0-9, '-')")
    out = capsys.readouterr().out
    assert_said(out, "tags.sink.invalid", f"fail  tags: {error}")
    assert_said(out, "tags.sink.invalid", f"fail  [enrich]: {error}")
    (tmp_path / "tags.txt").unlink()
    assert main(argv) == 2
    out = capsys.readouterr().out
    error = (f"the [enrich] tag list {str(tmp_path / 'tags.txt')!r} cannot be read (No such "
             f"file or directory)")
    assert_said(out, "tags.own.unreadable", f"fail  tags: {error}")
    assert_said(out, "tags.own.unreadable", f"fail  [enrich]: {error}")


def test_check_passes_with_warnings_and_skips(tmp_path, monkeypatch, capsys):
    from tests.cli_helpers import fake_bank
    fake_bank(monkeypatch)
    db = tmp_path / "spine.db"
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 0
    capsys.readouterr()
    cfg = toml(tmp_path, f'db = "{db}"\n[[sources]]\npath = "{BASE}"\nformat = "perplexity"\n'
                         + ONE_SINK)
    assert main(["check", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "ok    db: 1 chat"
    assert out[-1] == "all checks passed"
    assert len(runs(db)) == 1                       # the ingest; check writes no run record


def test_check_flags_select_the_parts(tmp_path, monkeypatch, capsys):
    from tests.cli_helpers import fake_bank
    fake_bank(monkeypatch)
    cfg = toml(tmp_path, f'[[sources]]\npath = "{BASE}"\nformat = "perplexity"\n' + ONE_SINK
                         + hindsight_sink("b", "other") + hindsight_sink("c", "third"))
    db = str(tmp_path / "d.db")
    assert main(["check", "--config", str(cfg), "--db", db, "--ssot", "--sources"]) == 0
    assert [line.split(":")[0] for line in capsys.readouterr().out.splitlines()] == [
        "ok    db", f"ok    source perplexity {BASE}", "all checks passed"]
    assert main(["check", "--config", str(cfg), "--db", db, "--sink", "c", "--sink", "b"]) == 0
    assert [line.split(":")[0] for line in capsys.readouterr().out.splitlines()] == [
        "warn  sink 'b'", "warn  sink 'c'", "all checks passed"]
    assert main(["check", "--config", str(cfg), "--db", db, "--enrich"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "skip  [enrich]: no [enrich] (non-LLM mode)", "all checks passed"]
    assert main(["check", "--config", str(cfg), "--db", db, "--sink", "nope"]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "fail  sink 'nope': no such sink in spine.toml; defined: main, b, c", "1 problem(s)"]


def _archive_setup(tmp_path, archive=True):
    """A spine.toml in tmp_path with a perplexity folder (BASE), a Claude Code project folder
    (a copy of the fixtures) and, with `archive`, `[archive] path = "arc"`; returns (config,
    perplexity folder, claude code folder)."""
    upload = tmp_path / "pplx"
    upload.mkdir()
    copy_to(upload, BASE)
    cc = copy_to(tmp_path, FIX_CLAUDE_CODE, "proj")
    cfg = toml(tmp_path, f"""
db = "{tmp_path / 'db'}"
{'[archive]' if archive else ''}
{'path = "arc"' if archive else ''}

[[sources]]
path = "{upload}"
format = "perplexity"

[[sources]]
path = "{cc}"
format = "claude-code"
""")
    return cfg, upload, cc


def test_ingest_with_archive_mirrors_claude_code_and_prints_section(tmp_path, capsys):
    cfg, upload, cc = _archive_setup(tmp_path)
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    n = sum(1 for f in cc.rglob("*") if f.is_file())
    assert out[0].startswith(f"  [perplexity] {upload}: ")
    assert out[0].endswith(" n_removed=1 n_archived=1")
    section = out.index("--- archive ---")
    assert out[section + 1:section + 1 + n] == [
        f"[{i}/{n}] proj/{rel} -> archived" for i, rel in enumerate(
            sorted(f.relative_to(cc).as_posix() for f in cc.rglob("*") if f.is_file()), 1)]
    assert out[section + 1 + n] == f"  [claude-code] {cc}: n_files={n} n_archived={n}"
    assert out[-1].startswith("TOTAL ") and out[-1].endswith(f" n_archived={n + 1}")
    assert len(list((tmp_path / "arc" / "perplexity").iterdir())) == 1
    packed = tmp_path / "arc" / "claude-code" / "proj" / "linear.jsonl.xz"
    assert lzma.decompress(packed.read_bytes()) == (cc / "linear.jsonl").read_bytes()
    r = runs(tmp_path / "db")[0]
    assert (r.details["ingest"]["n_archived"], r.details["ingest"]["unarchived"]) == (n + 1, [])

    # A second run: nothing changed, so the section has no counter line.
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    section = out.index("--- archive ---")
    assert out[section + 1] == f"  [claude-code] {cc}: n_files={n} n_archived=0"
    assert not any(re.match(r"^\[\d+/\d+\] ", line) for line in out)


def test_ingest_lines_show_the_name(tmp_path, capsys):
    """The entry lines, the archive section's and a strict abort name each source by its name,
    not its format."""
    upload = tmp_path / "pplx"
    upload.mkdir()
    copy_to(upload, BASE)
    cc = copy_to(tmp_path, FIX_CLAUDE_CODE, "proj")
    cfg = toml(tmp_path, f"""
db = "{tmp_path / 'db'}"
[archive]
path = "arc"

[[sources]]
path = "{upload}"
format = "perplexity"
name = "home"

[[sources]]
path = "{cc}"
format = "claude-code"
name = "work"
""")
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    n = sum(1 for f in cc.rglob("*") if f.is_file())
    assert out[0].startswith(f"  [home] {upload}: n_files=1 ")
    assert out[1].startswith(f"  [work] {cc}: n_files=")
    assert f"  [work] {cc}: n_files={n} n_archived={n}" in out
    (tmp_path / "bad").mkdir()
    folder, latin1 = dir_with_a_latin1_file(tmp_path / "bad", BASE)
    assert main(["ingest", str(folder), "--source", "perplexity", "--name", "home", "--db",
                 str(tmp_path / "db"), "--strict"]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"strict abort [home {folder}]: {latin1}: {LATIN1_REASON}"]


def test_ingest_name_flag(tmp_path, capsys):
    """`--name` names the source of an explicit path (the format without it); without a path it
    is a misused flag, and a name outside SOURCE_NAME is refused."""
    from spine.log import EventLog
    db = tmp_path / "db"
    export = FIX_OPENWEBUI / "chat-export-basic.json"
    assert main(["ingest", str(copy_to(tmp_path, export)), "--source", "openwebui", "--name",
                 "home", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("  [home] ")
    with closing(EventLog(db)) as log:
        names = {ev.meta["source_name"] for ev in read_events(log)}
    assert names == {"home"}

    assert main(["ingest", "--name", "home", "--db", str(db)]) == 2
    assert "ingest: --name only applies to a single explicit path" in capsys.readouterr().out

    assert main(["ingest", str(copy_to(tmp_path, export)), "--source", "openwebui", "--name",
                 "Bad", "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "ingest: --name 'Bad': a lowercase letter, then up to 39 lowercase letters, digits, "
        "_ or -"]


def test_ingest_without_archive_prints_no_archive_section(tmp_path, capsys):
    cfg, upload, cc = _archive_setup(tmp_path, archive=False)
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "--- archive ---" not in out and "n_archived" not in out
    assert not (tmp_path / "arc").exists() and not any(upload.iterdir())


def test_ingest_with_archive_but_no_folder_entry_prints_no_archive_section(tmp_path, capsys):
    upload = tmp_path / "pplx"
    upload.mkdir()
    copy_to(upload, BASE)
    cfg = toml(tmp_path, f"""
db = "{tmp_path / 'db'}"
[archive]
path = "arc"

[[sources]]
path = "{upload}"
format = "perplexity"
""")
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "--- archive ---" not in out and "n_archived=1" in out


def test_unarchived_file_ends_with_rc_2(tmp_path, capsys, monkeypatch):
    cfg, upload, cc = _archive_setup(tmp_path)
    [src] = upload.iterdir()
    monkeypatch.setattr(Archive, "keep", raising(OSError(28, "No space left on device")))
    assert main(["ingest", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    reason = "OSError: [Errno 28] No space left on device"
    assert out[1] == f"    NOT ARCHIVED {src}: {reason}"
    assert src.exists()
    assert "n_archived=" not in out[0]
    r = runs(tmp_path / "db")[0]
    assert r.rc == 2 and r.details["ingest"]["unarchived"] == [[str(src), reason]]


def test_a_file_that_cannot_be_mirrored_ends_with_rc_2(tmp_path, capsys, monkeypatch):
    cfg, upload, cc = _archive_setup(tmp_path)
    mirror_file = Archive._mirror_file

    def fail_on_linear(self, fmt, src, rel, failed):
        if src.name == "linear.jsonl":
            raise OSError(5, "Input/output error")
        return mirror_file(self, fmt, src, rel, failed)

    monkeypatch.setattr(Archive, "_mirror_file", fail_on_linear)
    assert main(["ingest", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    n = sum(1 for f in cc.rglob("*") if f.is_file())
    reason = "OSError: [Errno 5] Input/output error"
    line = out.index(f"  [claude-code] {cc}: n_files={n} n_archived={n - 1}")
    assert out[line + 1] == f"    NOT ARCHIVED {cc / 'linear.jsonl'}: {reason}"
    assert out[-1].endswith(f" n_archived={n}")          # n - 1 mirrored + the upload
    r = runs(tmp_path / "db")[0]
    assert r.rc == 2
    assert r.details["ingest"]["unarchived"] == [[str(cc / "linear.jsonl"), reason]]


def test_one_off_single_claude_code_file_is_not_mirrored(tmp_path, capsys):
    cfg = toml(tmp_path, '[archive]\npath = "arc"\n')
    cc = copy_to(tmp_path, FIX_CLAUDE_CODE / "linear.jsonl")
    assert main(["ingest", str(cc), "--source", "claude-code", "--config", str(cfg),
                 "--db", str(tmp_path / "db")]) == 0
    assert "--- archive ---" not in capsys.readouterr().out
    assert cc.exists() and not (tmp_path / "arc").exists()


def test_one_off_claude_code_folder_is_mirrored(tmp_path, capsys):
    cfg = toml(tmp_path, '[archive]\npath = "arc"\n')
    cc = copy_to(tmp_path, FIX_CLAUDE_CODE, "proj")
    assert main(["ingest", str(cc), "--source", "claude-code", "--config", str(cfg),
                 "--db", str(tmp_path / "db")]) == 0
    assert "--- archive ---" in capsys.readouterr().out
    assert (tmp_path / "arc" / "claude-code" / "proj" / "linear.jsonl.xz").is_file()


def test_one_off_upload_is_archived_when_config_has_archive(tmp_path, capsys):
    cfg = toml(tmp_path, '[archive]\npath = "arc"\nlevel = 1\n')
    src = copy_to(tmp_path, BASE)
    assert main(["ingest", str(src), "--source", "perplexity", "--config", str(cfg),
                 "--db", str(tmp_path / "db")]) == 0
    assert not src.exists()
    [kept] = (tmp_path / "arc" / "perplexity" / "perplexity").iterdir()
    assert kept.name.endswith(f"-{BASE.name}.xz")
    assert lzma.decompress(kept.read_bytes()) == BASE.read_bytes()
    assert "--- archive ---" not in capsys.readouterr().out


# --- paths of spine.toml are anchored to its folder ---------------------------------------------

def test_a_relative_source_path_and_the_default_db_lie_below_the_config(tmp_path, monkeypatch,
                                                                        capsys):
    """Run from another folder: the [[sources]] path and the default db (no `db` key) are
    taken below spine.toml's folder, not the current one; check reads the same source."""
    inst = tmp_path / "instance"
    (inst / "in").mkdir(parents=True)
    shutil.copy(BASE, inst / "in")
    cfg = toml(inst, '[[sources]]\npath = "in"\nformat = "perplexity"\n')
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    capsys.readouterr()
    assert main(["check", "--sources", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("ok    source perplexity in: ")
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"  [perplexity] {inst / 'in'}: n_files=1 n_new=4 ")
    assert (inst / "knowledge" / "spine.db").is_file()
    assert not (tmp_path / "elsewhere" / "knowledge").exists()


def test_a_relative_db_flag_stays_relative_to_the_current_folder(tmp_path, monkeypatch):
    inst = tmp_path / "instance"
    (inst / "in").mkdir(parents=True)
    shutil.copy(BASE, inst / "in")
    cfg = toml(inst, '[[sources]]\npath = "in"\nformat = "perplexity"\n')
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert main(["ingest", "--config", str(cfg), "--db", "my.db"]) == 0
    assert (tmp_path / "elsewhere" / "my.db").is_file()
    assert not (inst / "knowledge").exists()


@pytest.mark.parametrize("argv", [["stats"], ["sync"]])
def test_a_spine_toml_that_is_no_utf8_text_is_a_config_error(tmp_path, capsys, argv):
    cfg = tmp_path / "spine.toml"
    cfg.write_bytes('author = "Jürgen"\n'.encode("latin-1"))
    capsys.readouterr()
    assert main([*argv, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"config error: {cfg} is not UTF-8 text"]


@pytest.mark.parametrize("argv", [["check"], ["stats"]])
def test_a_tilde_that_cannot_be_expanded_is_a_config_error(tmp_path, capsys, argv):
    cfg = toml(tmp_path, '[[sources]]\npath = "~nosuchuser-spine-test/x"\n'
                         'format = "claude-code"\n')
    capsys.readouterr()
    assert main([*argv, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "config error: path '~nosuchuser-spine-test/x': the ~ cannot be expanded (no such user "
        "or no home folder)"]


# --- reading commands never create a database ---------------------------------------------------

@pytest.mark.parametrize("argv", [["stats"], ["docs"], ["export", "out.jsonl"],
                                  ["backup", "copy.db"]], ids=lambda a: a[0])
def test_a_reading_command_refuses_a_missing_database(tmp_path, monkeypatch, capsys, argv):
    """A mistyped --db is one line and rc 2, and nothing is created there."""
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "typo" / "spine.db"
    capsys.readouterr()
    assert main([*argv, "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"{argv[0]} failed: no database at {db}"]
    assert sorted(p.name for p in tmp_path.iterdir()) == []


def test_import_creates_no_database_for_a_dump_it_cannot_read(tmp_path, capsys):
    db = tmp_path / "fresh" / "spine.db"
    assert main(["import", str(tmp_path / "missing.jsonl"), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines()[0].startswith(
        f"import failed: cannot read {tmp_path / 'missing.jsonl'}: ")
    assert not (tmp_path / "fresh").exists()


@pytest.mark.parametrize("argv", [["stats"], ["docs"], ["export", "out.jsonl"],
                                  ["backup", "copy.db"]], ids=lambda a: a[0])
def test_a_reading_command_refuses_a_folder_as_database(tmp_path, monkeypatch, capsys, argv):
    """A folder given as --db is the same line for every command that never creates its
    database, and nothing is written into it."""
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "folder"
    db.mkdir()
    capsys.readouterr()
    assert main([*argv, "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"cannot use the database {db}: is a folder"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["folder"]
    assert list(db.iterdir()) == []


@pytest.mark.parametrize("argv", [["stats"], ["docs"], ["export", "out.jsonl"]],
                         ids=lambda a: a[0])
def test_a_reading_command_leaves_the_database_as_it_was(tmp_path, monkeypatch, argv):
    """Opened read-only: a database from before a table (here: only events) gets none."""
    import sqlite3
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "x.db"
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity",
                 "--db", str(db)]) == 0
    with closing(sqlite3.connect(db)) as con:
        for table in ("runs", "deleted_documents", "sink_cursors", "enrichments", "approvals"):
            con.execute(f"DROP TABLE IF EXISTS {table}")
        con.execute("PRAGMA journal_mode=DELETE")
    before = db.read_bytes()
    assert main([*argv, "--db", str(db)]) == 0
    assert db.read_bytes() == before
    with closing(sqlite3.connect(db)) as con:
        tables = {name for (name,) in con.execute("SELECT name FROM sqlite_master "
                                                  "WHERE type = 'table'")}
    assert "runs" not in tables and "deleted_documents" not in tables
