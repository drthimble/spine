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


def _toml(tmp_path, text, name="spine.toml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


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
    src = (Path("tests/fixtures/chatgpt/linear.json")).read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "all.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[knowledge]]
path = "tests/fixtures/perplexity"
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

    def fake_build(args):
        captured["provider"] = args.provider
        captured["base_url"] = args.base_url
        captured["bank"] = args.bank
        captured["api_key"] = args.api_key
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
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: captured.update(base_url=args.base_url) or FakeSink())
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
    src = Path("tests/fixtures/chatgpt/linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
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
path = "tests/fixtures/perplexity"
format = "perplexity"
""")
    rc = main(["ingest", "--config", str(cfg)])
    assert rc == 0                                   # non-strict: bad entry rejected, rest run
    out = capsys.readouterr().out
    assert "REJECTED" in out                         # the bad entry was reported
    # the good entry still landed in the db:
    main(["stats", "--config", str(cfg)])
    assert "perplexity" in capsys.readouterr().out


def test_cli_tag_against_fake_classifier(tmp_path, monkeypatch):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.tagger import TagStore
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")

    # swap the real LLM for a deterministic fake
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("IT", 0.9)]))
    rc = cli.main(["tag", "--db", str(db), "--taxonomy", str(tax),
                   "--base-url", "http://x", "--model", "m"])
    assert rc == 0
    log = EventLog(db)
    docs = log.document_ids()
    log.close()
    store = TagStore(db)
    assert docs and all(store.get_tags(d) == ("IT",) for d in docs)
    store.close()


def test_cli_tag_rerun_omits_already_tagged(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    log = EventLog(db)
    doc_id = log.document_ids()[0]
    log.close()
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("IT", 0.9)]))
    argv = ["tag", "--db", str(db), "--taxonomy", str(tax),
            "--base-url", "http://x", "--model", "m"]

    cli.main(argv)                                   # first pass: classifies the conversation
    first = capsys.readouterr().out
    assert doc_id in first and "tagged=1" in first

    cli.main(argv)                                   # nothing changed -> the doc is skipped
    second = capsys.readouterr().out
    assert doc_id not in second                      # ignored conversations aren't listed
    assert "skipped=1" in second and "tagged=0" in second


def test_cli_tag_missing_config_errors(tmp_path):
    from spine import cli
    db = tmp_path / "t.db"
    from spine.log import EventLog
    EventLog(db).close()
    rc = cli.main(["tag", "--db", str(db)])   # no taxonomy/base-url/model, no config
    assert rc == 2


def test_cli_run_with_tag_orders_ingest_tag_sync(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")
    cfgfile = tmp_path / "spine.toml"
    cfgfile.write_text(f'''
db = "{db}"
[[knowledge]]
path = "{BASE}"
format = "perplexity"
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
''', encoding="utf-8")

    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("IT", 0.95)]))
    rc = cli.main(["run", "--tag", "--config", str(cfgfile)])
    assert rc == 0
    # tag pass ran BEFORE sync, so the sink received the IT tag
    assert all(t == ("IT",) for t in fake.tags_by_doc.values())


def test_cli_import_with_tag(tmp_path, monkeypatch):
    from spine import cli
    from spine.log import EventLog
    from spine.tagger import TagStore
    from spine.tagger.classify import FakeClassifier

    # build a JSONL dump to import
    db1 = tmp_path / "db1"
    cli.main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db1)])
    dump = tmp_path / "dump.jsonl"
    cli.main(["export", str(dump), "--db", str(db1)])

    # import into a fresh DB with --tag
    db2 = tmp_path / "db2"
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("Medical", 0.8)]))
    rc = cli.main(["import", str(dump), "--db", str(db2),
                   "--tag", "--taxonomy", str(tax), "--base-url", "http://x", "--model", "m"])
    assert rc == 0
    log = EventLog(db2)
    docs = log.document_ids()
    log.close()
    store = TagStore(db2)
    assert docs and all(store.get_tags(d) == ("Medical",) for d in docs)
    store.close()


def test_cli_ingest_with_tag_no_sink_needed(tmp_path, monkeypatch):
    from spine import cli
    from spine.tagger import TagStore
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("AI", 0.9)]))
    rc = cli.main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db),
                   "--tag", "--taxonomy", str(tax), "--base-url", "http://x", "--model", "m"])
    assert rc == 0
    from spine.log import EventLog
    log = EventLog(db)
    docs = log.document_ids()
    log.close()
    store = TagStore(db)
    assert docs and all(store.get_tags(d) == ("AI",) for d in docs)
    store.close()


def test_cli_sync_tags_filter_routes(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\nGardening\nIT\n", encoding="utf-8")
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
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
""")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("Medical", 0.9)]))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    assert cli.main(["tag", "--config", str(cfg)]) == 0          # doc now settled as Medical

    med = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: med)
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "med", "--tags", "Medical"])
    assert rc == 0 and med.calls >= 1                            # matching filter -> pushed

    gard = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: gard)
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "garden", "--tags", "Gardening"])
    assert rc == 0 and gard.calls == 0                           # non-match -> excluded


def test_cli_old_config_with_require_tags_is_rejected(tmp_path, capsys):
    cfg = _toml(tmp_path, f"""
db = "{tmp_path / 's.db'}"
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
tags = ["Medical"]
require_tags = true
""")
    assert main(["sync", "--config", str(cfg)]) == 2
    assert "require_tags was removed" in capsys.readouterr().out


def test_cli_require_tags_flag_is_gone(capsys):
    import pytest
    with pytest.raises(SystemExit):                  # argparse rejects the removed flag
        main(["sync", "--require-tags"])
    assert "unrecognized arguments: --require-tags" in capsys.readouterr().err


_NON_LLM_MSG = ("sink {name!r}: filters by tags but no [tagger] is configured (non-LLM mode) — "
                "remove the tags filter or configure [tagger]")


def test_cli_tags_filter_without_tagger_is_a_config_error(tmp_path, monkeypatch, capsys):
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
tags = ["Medical"]
[[sink]]
name = "all"
provider = "hindsight"
base_url = "http://x"
bank = "all"
""")
    sinks = {}
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: sinks.setdefault(args.bank, FakeSink(namespace=args.bank)))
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


def test_cli_tags_flag_without_tagger_is_a_config_error(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no ./spine.toml -> no [tagger]
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    capsys.readouterr()
    assert main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "k",
                 "--base-url", "http://x", "--tags", "Medical"]) == 2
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


def test_cli_hindsight_waits_for_settled_tags_when_tagger_configured(tmp_path, monkeypatch):
    from spine import cli
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\n", encoding="utf-8")
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{BASE}"\nformat = "perplexity"\n'
                          + _ONE_SINK
                          + f'[tagger]\ntaxonomy = "{tax}"\nbase_url = "http://x"\nmodel = "m"\n')
    posted = _hindsight_posts(monkeypatch)
    assert main(["ingest", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert posted == []                                    # not tagged yet: Hindsight waits
    assert _runs(db)[0].details["sinks"]["main"]["n_deferred"] == 1

    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("IT", 0.9)]))
    assert main(["tag", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [item["tags"] for item in posted] == [["IT"]]   # pushed once, already with its tags


def test_cli_hindsight_pushes_immediately_without_tagger(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{BASE}"\nformat = "perplexity"\n'
                          + _ONE_SINK)
    posted = _hindsight_posts(monkeypatch)
    assert main(["run", "--config", str(cfg)]) == 0
    assert len(posted) == 1 and "tags" not in posted[0]    # non-LLM mode: at once, no tags
    assert _runs(db)[0].details["sinks"]["main"]["n_deferred"] == 0


def test_cli_preconditions_follow_requires_uses_and_tagger(tmp_path):
    import argparse
    from spine import cli
    from spine.config import Config, TaggerConfig
    from spine.log import EventLog
    from spine.sink.hindsight import HindsightSink
    from spine.sink.preconditions import TagsSettled
    from spine.sink.radar import RadarSink
    from spine.tagger import TagStore, load_taxonomy

    tax = tmp_path / "tags.txt"
    tax.write_text("IT\n", encoding="utf-8")
    db = tmp_path / "t.db"
    log, store = EventLog(db), TagStore(db)
    tagger = Config(tagger=TaggerConfig(taxonomy=str(tax)))
    hindsight, radar = HindsightSink("http://x", "k"), RadarSink("http://x", "r")

    class _RequiresAreas:                                  # a sink type that cannot do without
        namespace = ""
        requires = frozenset({"areas"})

    def pre(sink, tags=(), cfg=None):
        args = argparse.Namespace(_config=cfg, tags=tags, sink_name="s")
        taxonomy_fp, taxonomy_error = cli._taxonomy_fingerprint(args)
        return cli._preconditions_for(args, sink, log, store, taxonomy_fp=taxonomy_fp,
                                      taxonomy_error=taxonomy_error)

    assert pre(radar) == ([], None)                        # needs nothing, uses nothing
    assert pre(radar, cfg=tagger) == ([], None)            # the radar does not use areas
    assert pre(hindsight) == ([], None)                    # uses areas, but no tagger: at once
    (gate,), error = pre(hindsight, cfg=tagger)            # uses areas and a tagger exists
    assert error is None and isinstance(gate, TagsSettled)
    assert gate.taxonomy_fp == load_taxonomy(tax).fingerprint
    (gate,), error = pre(radar, tags=("IT",), cfg=tagger)  # a tags filter needs areas
    assert error is None and isinstance(gate, TagsSettled)
    assert pre(radar, tags=("IT",)) == ([], _NON_LLM_MSG.format(name="s"))
    assert pre(_RequiresAreas())[1] == _NON_LLM_MSG.format(name="s")
    no_taxonomy = Config(tagger=TaggerConfig(base_url="http://x", model="m"))
    assert pre(radar, tags=("IT",), cfg=no_taxonomy)[1] == _NON_LLM_MSG.format(name="s")
    gone = tmp_path / "gone.txt"                           # configured, but cannot be read
    unreadable = Config(tagger=TaggerConfig(taxonomy=str(gone)))
    gone_msg = f"sink 's': the [tagger] taxonomy {str(gone)!r} cannot be read ("
    assert pre(radar, cfg=unreadable) == ([], None)        # needs nothing: unaffected
    assert pre(hindsight, cfg=unreadable)[0] == []
    assert pre(hindsight, cfg=unreadable)[1].startswith(gone_msg)
    assert pre(radar, tags=("IT",), cfg=unreadable)[1].startswith(gone_msg)
    log.close(); store.close()


def test_cli_sync_warns_when_nothing_tagged_yet(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.ingest import ingest_path
    from spine.log import EventLog

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\n", encoding="utf-8")
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
tags = ["Medical"]
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
""")
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0                                  # deferral is NOT a failure
    out = capsys.readouterr().out
    assert "WARNING" in out and "spine tag" in out
    assert "deferred=1" in out and fake.calls == 0


def test_cli_run_with_routing_filter(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\nGardening\n", encoding="utf-8")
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
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
""")
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("Medical", 0.9)]))
    # run --tag does ingest -> tag -> sync; --tags Medical filters at the sync stage
    rc = cli.main(["run", "--tag", "--config", str(cfg), "--tags", "Medical"])
    assert rc == 0 and fake.calls >= 1          # routing flags reached sync via the run path


def test_cli_sync_tags_flag_overrides_config(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\nGardening\n", encoding="utf-8")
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
tags = ["Gardening"]
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
""")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("Medical", 0.9)]))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    assert cli.main(["tag", "--config", str(cfg)]) == 0
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    # config filter is Gardening (would exclude the Medical-tagged doc); --tags Medical must
    # OVERRIDE config -> the doc matches -> pushed.
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "med", "--tags", "Medical"])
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
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: seen.append(args.bank) or FakeSink(namespace=args.bank))
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert seen == ["bank-a", "bank-b"]          # no --sink -> every sink, declaration order


def test_cli_sync_sink_flag_narrows_then_allows_override(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: seen.append(args.bank) or FakeSink(namespace=args.bank))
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
    src = Path("tests/fixtures/chatgpt/linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{gpt_dir}"\n'
                          f'format = "chatgpt"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: seen.append(args.bank) or FakeSink(namespace=args.bank))
    rc = cli.main(["run", "--config", str(cfg)])
    assert rc == 0
    assert seen == ["bank-a", "bank-b"]          # ingest once, then sync fans out to both


def test_cli_sync_fanout_applies_per_sink_routing(tmp_path, monkeypatch):
    # One Medical-tagged doc, two routed sinks in ONE fan-out run: the Medical sink takes it,
    # the Gardening sink excludes it. This is the multi-bank routing workflow in a single command.
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\nGardening\n", encoding="utf-8")
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[knowledge]]
path = "{BASE}"
format = "perplexity"
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://x"
bank = "med-bank"
tags = ["Medical"]
[[sink]]
name = "garden"
provider = "hindsight"
base_url = "http://x"
bank = "garden-bank"
tags = ["Gardening"]
""")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("Medical", 0.9)]))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    assert cli.main(["tag", "--config", str(cfg)]) == 0          # doc settled as Medical

    by_bank = {}

    def build(args):
        by_bank[args.bank] = FakeSink(namespace=args.bank)
        return by_bank[args.bank]

    monkeypatch.setattr(cli, "_build_sink", build)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert by_bank["med-bank"].calls >= 1        # Medical matched the med filter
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
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: Boom("bank-a") if args.bank == "bank-a" else good)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 2                               # the failing sink makes the overall rc nonzero
    assert good.calls >= 1                        # ...but the healthy sink still ran (isolation)


def test_cli_sync_fanout_advances_each_cursor_independently(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.sink.cursor import CursorStore

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    monkeypatch.setattr(cli, "_build_sink", lambda args: FakeSink(namespace=args.bank))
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: FakeSink(namespace=args.bank))
    assert cli.main(["sync", "--config", str(cfg)]) == 0        # advances both cursors to head

    counts = {}
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: counts.setdefault(args.bank, FakeSink(namespace=args.bank)))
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: FakeSink(namespace=args.bank))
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: sink)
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: sink)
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: by_bank[args.bank])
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: by_name[args.sink_name])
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
    monkeypatch.setattr(cli, "_build_sink", lambda args: by_name[args.sink_name])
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


def test_cli_with_author_on_a_radar_sink_is_an_error(tmp_path, capsys):
    """Review Focus 5: a sink whose provider cannot carry the author fails loud (rc 2) instead of
    syncing the chats without the name. The resolved provider counts, so --provider too."""
    db = tmp_path / "r.db"
    head = f'db = "{db}"\nauthor = "Ada Example"\n'
    radar = _toml(tmp_path, head + '[[sink]]\nname = "news"\nprovider = "radar"\n'
                                   'base_url = "http://x"\nbank = "radar"\nwith_author = true\n')
    capsys.readouterr()
    assert main(["sync", "--config", str(radar)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sync: sink 'news': with_author is only supported by provider(s): hindsight"]
    (r,) = _runs(db)
    assert r.details["sinks"]["news"] == {
        "error": "sync: sink 'news': with_author is only supported by provider(s): hindsight"}

    team = _toml(tmp_path, head + '[[sink]]\nname = "team"\nprovider = "hindsight"\n'
                                  'base_url = "http://x"\nbank = "team"\nwith_author = true\n',
                 name="team.toml")
    assert main(["sync", "--config", str(team), "--provider", "radar"]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sync: sink 'team': with_author is only supported by provider(s): hindsight"]


def test_cli_with_author_hands_the_instance_author_to_the_builder(tmp_path, monkeypatch):
    """`author` reaches only the with_author sink; the sink after it gets None, not a leftover.
    The real hindsight builder turns it into the author context."""
    from spine import cli
    from spine.log import EventLog
    from spine.sink import SINK_BUILDERS
    from spine.sink.base import FakeSink
    from spine.sink.branches import enumerate_branches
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

    def fake_build(args):
        authors[args.sink_name] = args.author
        built[args.sink_name] = SINK_BUILDERS[args.provider](args)   # real, never posted to
        return FakeSink(args.bank)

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

_INGEST_COUNTS = {"n_files", "n_new", "n_duplicate", "n_skipped", "n_rejected", "n_deleted"}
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
    src = Path("tests/fixtures/chatgpt/linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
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
        "sync: missing required sink config: provider, base-url, bank "
        "(set [[sink]] in spine.toml or pass --provider)")}}}


def test_cli_command_that_raises_is_recorded_with_rc_1(tmp_path, monkeypatch):
    import pytest
    from spine import cli

    def _boom(args):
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

    monkeypatch.setattr(cli, "_build_sink", lambda args: FakeSink())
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
provider = "bogus"
base_url = "http://x"
bank = "other"
""", name="fanout.toml")
    assert main(["sync", "--config", str(cfg)]) == 2
    (r,) = _runs(db)
    assert set(r.details) == {"sinks"}                     # no top-level error: per sink only
    assert r.details["sinks"]["broken"] == {
        "error": "sync: unknown sink provider 'bogus'; valid: hindsight, radar"}
    assert set(r.details["sinks"]["main"]) == _SINK_COUNTS
    assert r.details["sinks"]["main"]["n_items"] == 1


def test_cli_unreadable_taxonomy_skips_only_the_sinks_that_need_areas(tmp_path, monkeypatch,
                                                                       capsys):
    from spine import cli
    from spine.sink import SINK_BUILDERS
    from spine.sink.base import FakeSink

    db, doc, _ = _delete_setup(tmp_path, monkeypatch, FakeSink())
    radar = FakeSink()                 # needs nothing; the real HindsightSink uses areas
    monkeypatch.setattr(cli, "_build_sink", lambda args: radar if args.provider == "radar"
                        else SINK_BUILDERS[args.provider](args))
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK + """
[[sink]]
name = "radar"
provider = "radar"
base_url = "http://x"
bank = "r"

[tagger]
taxonomy = "does-not-exist.txt"
base_url = "http://x"
model = "m"
""", name="missing-tax.toml")
    missing = cfg.resolve().parent / "does-not-exist.txt"     # anchored at the config's folder
    msg = (f"sink 'main': the [tagger] taxonomy {str(missing)!r} cannot be read "
           f"(No such file or directory)")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.count(msg) == 1
    assert radar.calls == 1                                # the radar still ran
    (r,) = _runs(db)
    assert (r.command, r.rc) == ("sync", 2)
    assert set(r.details) == {"sinks"}
    assert r.details["sinks"]["main"] == {"error": msg}
    assert set(r.details["sinks"]["radar"]) == _SINK_COUNTS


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

    # Behind a tags filter with nothing tagged yet, the chat is deferred and the run warns.
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\n", encoding="utf-8")
    cfg = _toml(tmp_path, f'db = "{db}"\n[[sink]]\nname = "med"\nprovider = "hindsight"\n'
                          f'base_url = "http://x"\nbank = "k"\ntags = ["Medical"]\n'
                          f'[tagger]\ntaxonomy = "{tax}"\n', name="routed.toml")
    monkeypatch.setattr(cli, "_build_sink", lambda args: FakeSink())
    assert main(["sync", "--config", str(cfg)]) == 0     # all deferred + warned, not a failure
    counts = _runs(db)[0].details["sinks"]["med"]
    assert counts["n_deferred"] == 1 and "failed" not in counts
    assert any("spine tag" in w for w in counts["warnings"])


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
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "e.db"
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    assert main(["ingest", str(bad), "--source", "perplexity", "--db", str(db), "--strict"]) == 2
    r = _runs(db)[0]
    assert r.details["error"].startswith(f"strict abort [perplexity {bad}]: ")
    assert r.details["ingest"]["n_new"] == 0               # counts of the entries before the abort

    def _down(text, taxonomy):
        raise RuntimeError("LLM down")

    monkeypatch.setattr(cli, "_build_classifier", lambda args: FakeClassifier(_down))
    tax = tmp_path / "tags.txt"
    tax.write_text("IT\n", encoding="utf-8")
    assert main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db), "--tag",
                 "--taxonomy", str(tax), "--base-url", "http://x", "--model", "m"]) == 2
    r = _runs(db)[0]
    assert r.details["error"] == "tag: total=1 tagged=0 skipped=0 failed=1"
    assert r.details["ingest"]["n_new"] == 4
