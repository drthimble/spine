# tests/test_cli_approvals.py
import dataclasses
from pathlib import Path

from spine import wiring
from spine.approvals import ApprovalGate, ApprovalStore
from spine.cli import main
from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore
from spine.log import EventLog
from spine.runlog import RunLog
from spine.sink.cursor import CursorStore
from spine.messages import MESSAGES_ENV
from tests.cli_helpers import assert_said, chat_files, enrich_beside, enrich_now
from tests.enrich_helpers import put_enrichment
from tests.fakes import FakeSink, NoDeleteSink
from tests.helpers import chat_title, ingest_copy, needs_git, text

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"   # BASE, grown
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"

_SINKS = """
[hindsight.main]
url = "http://x"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"

[hindsight.team]
url = "http://x"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
approval = "manual"
with_author = true
"""


def _ssot(tmp_path, team_extra=""):
    """An SSOT holding BASE and LORA (one chat each) and a spine.toml with author "Ada Example",
    the auto sink `main` and the manual `team` sink (with_author). `team_extra` is appended
    right after the team table, so plain keys land in it and later tables follow it."""
    db = tmp_path / "a.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (base_doc,) = log.document_ids()
    ingest_copy(LORA, source="perplexity", log=log, now=ING)
    (lora_doc,) = set(log.document_ids()) - {base_doc}
    log.close()
    cfg = tmp_path / "spine.toml"
    cfg.write_text(f'db = "{db}"\nauthor = "Ada Example"\n' + _SINKS + team_extra,
                   encoding="utf-8")
    return db, cfg, base_doc, lora_doc


def _two_sinks(tmp_path, monkeypatch, team_extra=""):
    """_ssot, with every sink built as one FakeSink per sink name (looked up at build time,
    so a test may swap one in the dict before running a command)."""
    db, cfg, base_doc, lora_doc = _ssot(tmp_path, team_extra)
    sinks = {"main": FakeSink("knowledge"), "team": FakeSink("team")}
    monkeypatch.setattr(wiring, "build_sink",
                        lambda resolved, prepared: sinks[resolved.config.name])
    return db, cfg, sinks, base_doc, lora_doc


def _status(db, doc, sink="team"):
    log, store = EventLog(db), ApprovalStore(db)
    try:
        return ApprovalGate(log, store, sink).status(doc)
    finally:
        store.close()
        log.close()


def _retry_list(db):
    cursor = CursorStore(db)
    try:
        return cursor.pending_get("hindsight", "team")
    finally:
        cursor.close()


def _runs(db):
    """The run records of `db`, newest first."""
    runlog = RunLog(db)
    try:
        return runlog.last(20)
    finally:
        runlog.close()


def _rows(out):
    return [line.split("  ") for line in out.splitlines() if line.startswith("perplexity:")]


class _UsesTagsSink(FakeSink):
    """A FakeSink that uses tags, as HindsightSink does: with [enrich] configured, a chat waits
    until its enrichment is current."""
    enrichment = "used"


def test_approvals_lists_open_chats_and_approve_lets_the_next_sync_deliver(tmp_path, monkeypatch,
                                                                            capsys):
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch)
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    rows = _rows(out)
    assert sorted(r[0] for r in rows) == sorted([base_doc, lora_doc]) and {r[4] for r in rows} == {"new"}
    base_row = next(r for r in rows if r[0] == base_doc)
    assert base_row == [base_doc, "perplexity", ING, "4", "new", chat_title(db, base_doc)]
    assert out.splitlines()[-1] == "2 open for team"

    # The id twice approves it once.
    assert main(["approve", base_doc, base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"approved {base_doc}  {chat_title(db, base_doc)}",
        "next sync delivers 1 chat(s) to team"]
    assert _status(db, base_doc) == "approved" and _retry_list(db) == {base_doc}
    assert sinks["team"].calls == 0                       # no network: the sync delivers
    runlog = RunLog(db)
    (run,) = runlog.last(5)                               # one record, the id once
    runlog.close()
    assert (run.command, run.rc) == ("approve", 0) and run.finished_at is not None
    assert run.details == {"approve": {"sink": "team", "document_ids": [base_doc]}}

    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(sinks["team"].docs) == {base_doc}
    assert set(sinks["main"].docs) == {base_doc, lora_doc}


def test_approvals_print_the_own_title_and_the_enrichment_title(tmp_path, monkeypatch, capsys):
    """A chat with a stored enrichment ends its line in its own title and the enrichment's in
    parentheses; one without ends in its own title alone."""
    db, cfg, _, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch)
    log = EventLog(db)
    try:
        put_enrichment(db, log, base_doc, title="Perplexity-Export einrichten")
    finally:
        log.close()
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    lines = {line.split("  ")[0]: line for line in capsys.readouterr().out.splitlines()}
    assert lines[base_doc].endswith(
        f"new  {chat_title(db, base_doc)}  (Perplexity-Export einrichten)")
    assert lines[lora_doc].endswith(f"new  {chat_title(db, lora_doc)}")
    assert "(" not in lines[lora_doc].split("new  ", 1)[1]


def test_approvals_on_an_auto_sink_is_an_error(tmp_path, monkeypatch, capsys):
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    capsys.readouterr()
    for cmd in (["approvals"], ["approve", base_doc], ["reject", base_doc]):
        assert main(cmd + ["--sink", "main", "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f'{cmd[0]}: sink \'main\' has approval = "auto"; only sinks with approval = "manual" '
            f'take approvals']
    assert main(["approvals", "--sink", "nope", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "approvals: unknown --sink 'nope'; defined: main, team"]
    assert sinks["main"].deleted == [] and _status(db, base_doc, sink="main") == "new"

    no_sinks = tmp_path / "bare.toml"
    no_sinks.write_text(f'db = "{db}"\n', encoding="utf-8")
    for cmd in (["approvals"], ["approve", base_doc], ["reject", base_doc]):
        assert main(cmd + ["--sink", "team", "--config", str(no_sinks)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f"{cmd[0]}: no sink is defined; add a [sinks.<name>] to spine.toml (or pass --config)"]


def test_approvals_refuses_a_sink_sync_could_not_build(tmp_path, capsys):
    """The list builds the sink as sync does, like approve and reject: a key that cannot be read
    stops it with sync's message, rc 2."""
    db, cfg, base_doc, _ = _ssot(tmp_path)
    team = '[hindsight.team]\nurl = "http://x"\n'
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        team, team + 'token_file = "no-such-key"\n'), encoding="utf-8")
    key = str(tmp_path / "no-such-key")
    capsys.readouterr()
    for cmd in (["approvals"], ["approve", base_doc], ["reject", base_doc]):
        assert main(cmd + ["--sink", "team", "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f"sink 'team': the token file {key!r} cannot be read (No such file or directory)"]
    assert _status(db, base_doc) == "new"
    # The message names the key of the connection that was written, token_env as token_file.
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        'token_file = "no-such-key"', 'token_env = "SPINE_NO_SUCH_TOKEN"'), encoding="utf-8")
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sink 'team': token_env SPINE_NO_SUCH_TOKEN is not set"]


def test_approvals_warn_on_a_stale_tag(tmp_path, monkeypatch, capsys):
    """A tags filter naming a tag in no tag list (say the team removed it from its list) is
    a warning, not the sink's error: approvals (also --show), approve and reject build the sink,
    print the warning first and end with rc 2. The filter works as written: the old tag still
    takes the chats whose enrichment carries it."""
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(
        tmp_path, monkeypatch, team_extra='tags = ["nope"]\n' + enrich_beside(tmp_path, "ai\n"))
    enrich_now(db, ("nope",), base_doc)
    enrich_now(db, ("ai",), lora_doc)
    warning = "WARNING: sink 'team': tags filter names tag(s) in no tag list: nope"
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert out.splitlines()[0] == warning and out.count("WARNING") == 1
    assert [r[0] for r in _rows(out)] == [base_doc]
    assert out.splitlines()[-1] == "1 open for team"
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert out.splitlines()[0] == warning and f"=== {base_doc} ===" in out
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        warning, f"approved {base_doc}  {chat_title(db, base_doc)}",
        "next sync delivers 1 chat(s) to team"]
    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[0] == warning and out.count(warning) == 1
    assert _status(db, base_doc) == "rejected"


_LEFT_OUT = "WARNING: sink 'side': no working copy (run spine wiki init); its tags are left out"


def _side_wiki(tmp_path, monkeypatch, filtered):
    """_two_sinks in the folder `tmp_path` (made here) with [enrich] and a wiki sink `side`
    whose working copy is missing, so the effective tag list warns that its tags are left
    out; the team sink filters by the tag ai when `filtered`. Every chat is enriched with ai."""
    tmp_path.mkdir(exist_ok=True)
    team = 'tags = ["ai"]\n' if filtered else ""
    db, cfg, _, base_doc, _ = _two_sinks(
        tmp_path, monkeypatch,
        team_extra=(team + '\n[sinks.side]\nprovider = "wiki"\nrepo = "side"\n'
                    + enrich_beside(tmp_path)))
    enrich_now(db, ("ai",))
    return db, cfg, base_doc


def test_approvals_print_the_tag_list_warnings_only_with_a_tags_filter(tmp_path, monkeypatch,
                                                                       capsys):
    """The tag list matters to a sink only through its tags filter, as in sync: a wiki left out
    of it is a WARNING first (rc 2) in approvals, list and --show, for a sink with a filter, and
    nothing for one without."""
    db, cfg, base_doc = _side_wiki(tmp_path, monkeypatch, True)
    capsys.readouterr()
    for show in ([], ["--show", base_doc]):
        assert main(["approvals", "--sink", "team", *show, "--config", str(cfg)]) == 2
        out = capsys.readouterr().out.splitlines()
        assert out[0] == _LEFT_OUT and out.count(_LEFT_OUT) == 1

    # The app (SPINE_MESSAGES=json) gets the warning's code just before it.
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.sink.no_copy", _LEFT_OUT)
    monkeypatch.delenv(MESSAGES_ENV)

    db, cfg, base_doc = _side_wiki(tmp_path / "unfiltered", monkeypatch, False)
    capsys.readouterr()
    for show in ([], ["--show", base_doc]):
        assert main(["approvals", "--sink", "team", *show, "--config", str(cfg)]) == 0
        assert "WARNING" not in capsys.readouterr().out


def test_approve_and_reject_print_the_tag_list_warnings_only_with_a_tags_filter(
        tmp_path, monkeypatch, capsys):
    """As approvals: approve and reject print the warnings of the tag list first (rc 2) for a
    sink with a tags filter, and none for a sink without; the decision is made either way."""
    db, cfg, base_doc = _side_wiki(tmp_path, monkeypatch, True)
    capsys.readouterr()
    for cmd in ("approve", "reject"):
        assert main([cmd, base_doc, "--sink", "team", "--config", str(cfg)]) == 2
        out = capsys.readouterr().out.splitlines()
        assert out[0] == _LEFT_OUT and out.count(_LEFT_OUT) == 1
    assert _status(db, base_doc) == "rejected"

    db, cfg, base_doc = _side_wiki(tmp_path / "unfiltered", monkeypatch, False)
    capsys.readouterr()
    for cmd in ("approve", "reject"):
        assert main([cmd, base_doc, "--sink", "team", "--config", str(cfg)]) == 0
        assert "WARNING" not in capsys.readouterr().out
    assert _status(db, base_doc) == "rejected"


def test_an_unreadable_own_tag_list_still_stops_a_filtered_sink(tmp_path, monkeypatch, capsys):
    """Without the own tag list there is no effective list: a sink with a tags filter stays
    refused with that error (no warning about its tags), in the approval commands as in sync,
    where the other sinks still run."""
    db, cfg, sinks, base_doc, _ = _two_sinks(
        tmp_path, monkeypatch, team_extra=('tags = ["ai"]\n\n[enrich]\nbase_url = "http://x"\n'
                                           'model = "m"\ntags = "missing.txt"\n'))
    error = (f"sink 'team': the [enrich] tag list {str(tmp_path / 'missing.txt')!r} cannot be "
             f"read (No such file or directory)")
    capsys.readouterr()
    for cmd in (["approvals"], ["approve", base_doc], ["reject", base_doc]):
        assert main(cmd + ["--sink", "team", "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
    assert _status(db, base_doc) == "new"
    assert main(["sync", "--config", str(cfg)]) == 2
    assert error in capsys.readouterr().out.splitlines()
    assert sinks["team"].calls == 0 and len(sinks["main"].docs) == 2
    # The app (SPINE_MESSAGES=json) gets the error's code just before it, in each command.
    monkeypatch.setenv(MESSAGES_ENV, "json")
    for cmd in (["approvals"], ["approve", base_doc], ["reject", base_doc], ["sync"]):
        assert main(cmd + ["--sink", "team", "--config", str(cfg)]) == 2
        assert_said(capsys.readouterr().out, "tags.own.unreadable", error)


def test_approvals_all_shows_decided_chats_with_their_status(tmp_path, monkeypatch, capsys):
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["reject", lora_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert sinks["team"].deleted == [lora_doc]       # removed although it was never delivered
    capsys.readouterr()

    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert _rows(out) == [] and out.splitlines() == ["0 open for team"]

    assert main(["approvals", "--sink", "team", "--all", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert {r[0]: r[4] for r in _rows(out)} == {base_doc: "approved", lora_doc: "rejected"}
    assert out.splitlines()[-1] == "0 open for team"

    assert main(["approvals", "--sink", "team", "--all", "--match", "lora",
                 "--config", str(cfg)]) == 0
    assert [r[0] for r in _rows(capsys.readouterr().out)] == [lora_doc]

    # The approved chat grows: it is asked again, as "changed".
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)
    log.close()
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert {r[0]: r[4] for r in _rows(out)} == {base_doc: "changed"}
    assert out.splitlines()[-1] == "1 open for team"


def test_approvals_show_prints_the_author_context(tmp_path, capsys):
    from spine.branches import enumerate_branches
    from spine.sink.render import render_branch
    db, cfg, base_doc, _ = _ssot(tmp_path)      # a real HindsightSink, never contacted
    log = EventLog(db)
    (branch,) = enumerate_branches(log.events_for_document(base_doc))
    log.close()
    plain = render_branch(branch)
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert 'context: Conversation between Ada Example ("User") and an AI assistant: ' in out
    assert out == (f"=== {base_doc} ===\n"
                   f'context: Conversation between Ada Example ("User") and an AI assistant: '
                   f"{plain.context}\n"
                   f"timestamp: {plain.timestamp}\n"
                   f"tags: (none)\n"
                   f"\n"
                   f"{plain.content}\n")

    assert main(["approvals", "--sink", "team", "--show", "perplexity:nope",
                 "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == ["approvals: unknown document: perplexity:nope"]

    # --show prints one chat: the list's options would be ignored, so they are an error.
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--all", "--match", "x",
                 "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "approvals: --all and --match cannot be combined with --show"]


def test_approvals_show_prints_every_branch_and_other_items_as_json(tmp_path, monkeypatch,
                                                                     capsys):
    """Every branch is shown, each with the tags a delivery would carry; an item that is no
    SinkDocument (a sink rendering its own shape) is printed as JSON."""
    import json
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch,
                                                    team_extra=enrich_beside(tmp_path))
    sinks["team"] = _UsesTagsSink("team")
    log = EventLog(db)
    for name in (GROW, FIX / "Wie kann ich aus Perplexity meine Chats exportiere-3.md"):
        ingest_copy(name, source="perplexity", log=log, now=ING)   # grown, then forked
    log.close()
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    headers = [l for l in out if l.startswith("=== ")]
    assert len(headers) == 2 and headers[0] == f"=== {base_doc} ==="
    assert [l for l in out if l.startswith("tags: ")] == [
        "tags: (not summarized yet)"] * 2                   # not enriched yet

    enrich_now(db, ("medical", "ai"), base_doc, lora_doc)
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [l for l in out if l.startswith("tags: ")] == ["tags: medical, ai"] * 2

    class _TurnsSink(FakeSink):
        def render_chat(self, document_id, events, tags=()):
            return [[{"id": e.id, "content": e.content, "tags": list(tags)} for e in events[:1]]]
    sinks["team"] = _TurnsSink("team")
    assert main(["approvals", "--sink", "team", "--show", lora_doc, "--config", str(cfg)]) == 0
    log = EventLog(db)
    first = log.events_for_document(lora_doc)[0]
    log.close()
    assert capsys.readouterr().out == json.dumps(
        [{"id": first.id, "content": first.content, "tags": ["medical", "ai"]}],
        ensure_ascii=False, indent=2) + "\n"


def test_approvals_show_prints_the_items_with_a_blank_line_between_them(tmp_path, capsys):
    """Character for character: each item as the sink gets it, one blank line between two."""
    from spine.sink.hindsight import HindsightSink
    db, cfg, base_doc, _ = _ssot(tmp_path)      # a real HindsightSink, never contacted
    log = EventLog(db)
    for name in (GROW, FIX / "Wie kann ich aus Perplexity meine Chats exportiere-3.md"):
        ingest_copy(name, source="perplexity", log=log, now=ING)   # grown, then forked
    events = log.events_for_document(base_doc)
    log.close()
    sink = HindsightSink("http://x", "team", namespace="c/team", author="Ada Example")
    docs = sink.render_chat(base_doc, events)
    assert len(docs) == 2 and not any(doc.content.endswith("\n") for doc in docs)
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--config", str(cfg)]) == 0
    assert capsys.readouterr().out == "\n".join(
        f"=== {doc.document_id} ===\ncontext: {doc.context}\ntimestamp: {doc.timestamp}\n"
        f"tags: (none)\n\n{doc.content}\n" for doc in docs)


def test_approvals_show_says_when_the_enrichment_is_pending(tmp_path, monkeypatch, capsys):
    """With [enrich], the real HindsightSink (it uses tags) waits for a current enrichment:
    --show says so instead of `(none)`, and never shows the tags of a stale enrichment."""
    from spine.sink import hindsight

    def _no_network(req, timeout):
        raise AssertionError("approvals contacted the bank")

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_network)
    db, cfg, base_doc, _ = _ssot(tmp_path, team_extra=enrich_beside(tmp_path))

    def tags_lines():
        capsys.readouterr()
        assert main(["approvals", "--sink", "team", "--show", base_doc,
                     "--config", str(cfg)]) == 0
        return [l for l in capsys.readouterr().out.splitlines() if l.startswith("tags: ")]

    assert tags_lines() == ["tags: (not summarized yet)"]
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == ["0 open for team"]   # waiting: not listed

    enrich_now(db, ("ai",), base_doc)
    assert tags_lines() == ["tags: ai"]
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)    # the stored tags are stale now
    log.close()
    assert tags_lines() == ["tags: (not summarized yet)"]
    enrich_now(db, (), base_doc)                                 # current, but without tags
    assert tags_lines() == ["tags: (none)"]


def test_approve_with_one_unknown_id_writes_nothing(tmp_path, monkeypatch, capsys):
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    capsys.readouterr()
    assert main(["approve", base_doc, "perplexity:nope", "--sink", "team",
                 "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == ["approve: unknown document: perplexity:nope"]
    assert _status(db, base_doc) == "new" and _retry_list(db) == set()
    (run,) = _runs(db)
    assert (run.command, run.rc) == ("approve", 2)
    assert run.details == {"error": "approve: unknown document: perplexity:nope"}
    assert main(["sync", "--config", str(cfg)]) == 0
    assert sinks["team"].calls == 0


def test_reject_with_one_unknown_id_records_the_error(tmp_path, monkeypatch, capsys):
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    capsys.readouterr()
    assert main(["reject", base_doc, "perplexity:nope", "--sink", "team",
                 "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == ["reject: unknown document: perplexity:nope"]
    assert _status(db, base_doc) == "new"
    (run,) = _runs(db)
    assert (run.command, run.rc) == ("reject", 2)
    assert run.details == {"error": "reject: unknown document: perplexity:nope"}


def test_approve_excluded_chat_is_an_error(tmp_path, monkeypatch, capsys):
    team_extra = 'tags = ["garden"]\n' + enrich_beside(tmp_path)
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch, team_extra=team_extra)
    enrich_now(db, ("medical",), base_doc, lora_doc)             # current, and not garden
    capsys.readouterr()
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"approve: {base_doc} is excluded by the tags filter of sink 'team' and would never be "
        f"delivered"]
    assert _status(db, base_doc) == "new" and _retry_list(db) == set()


def test_approve_says_which_chats_wait_for_their_enrichment(tmp_path, monkeypatch, capsys):
    """A chat whose enrichment is not current is approved, but the next sync does not deliver it
    yet: its line says so, and the count covers only the others."""
    team_extra = 'tags = ["medical"]\n' + enrich_beside(tmp_path)
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch, team_extra=team_extra)
    enrich_now(db, ("medical",), base_doc, lora_doc)
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)    # base_doc's enrichment is stale
    log.close()
    capsys.readouterr()

    assert main(["approve", base_doc, lora_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"approved {base_doc}  {chat_title(db, base_doc)}  (not summarized yet)",
        f"approved {lora_doc}  {chat_title(db, lora_doc)}",
        "next sync delivers 1 chat(s) to team"]
    assert _status(db, base_doc) == "approved" and _retry_list(db) == {base_doc, lora_doc}

    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(sinks["team"].docs) == {lora_doc}               # base_doc waits for its enrichment
    enrich_now(db, ("medical",), base_doc)                     # `spine enrich`
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(sinks["team"].docs) == {base_doc, lora_doc}


def test_approve_and_reject_a_deleted_chat_is_an_error(tmp_path, monkeypatch, capsys):
    """A deleted chat whose events are purged already is "deleted", not "unknown"."""
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    assert main(["delete", base_doc, "--yes", "--config", str(cfg)]) == 0
    assert sinks["team"].deleted == [base_doc]
    capsys.readouterr()
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"approve: {base_doc} is deleted"]
    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"reject: {base_doc} is deleted"]
    assert main(["approvals", "--sink", "team", "--show", base_doc, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"approvals: {base_doc} is deleted"]
    assert sinks["team"].deleted == [base_doc]                  # reject removed nothing
    assert _status(db, base_doc) == "new" and _retry_list(db) == set()


def test_reject_after_delivery_removes_it_from_this_sink_only(tmp_path, monkeypatch, capsys):
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(sinks["team"].docs) == {base_doc} and base_doc in sinks["main"].docs
    capsys.readouterr()

    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"rejected {base_doc}: removed from team"]
    assert sinks["team"].deleted == [base_doc] and sinks["team"].docs == {}
    assert base_doc in sinks["main"].docs and sinks["main"].deleted == []
    assert _status(db, base_doc) == "rejected"

    # A replay, so the gate really looks at the rejected chat (an incremental sync has nothing
    # left to do: the cursor is at the head and the retry list is empty).
    assert main(["sync", "--replay", "--sink", "team", "--config", str(cfg)]) == 0
    assert sinks["team"].docs == {}


class _FlakyDeleteSink(FakeSink):
    """A team bank whose first delete fails (Hindsight still extracting an async upload). Each
    call records the approval status the chat had at that moment."""

    def __init__(self, namespace, db):
        super().__init__(namespace)
        self.db = db
        self.failures_left = 1
        self.status_at_delete: list[str] = []

    def delete(self, document_ids):
        self.status_at_delete.append(_status(self.db, document_ids[0]))
        if self.failures_left:
            self.failures_left -= 1
            raise RuntimeError("open operations")
        super().delete(document_ids)


def test_reject_failed_removal_rc2_stays_rejected_and_rerun_removes(tmp_path, monkeypatch, capsys):
    """Reject while Hindsight still extracts."""
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    sinks["team"] = team = _FlakyDeleteSink("team", db)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(team.docs) == {base_doc}
    capsys.readouterr()

    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"rejected {base_doc}: removal failed: open operations",
        "re-run reject to retry the removal (the chat stays rejected)"]
    assert team.status_at_delete == ["rejected"]           # decided before the removal
    assert _status(db, base_doc) == "rejected" and team.deleted == []
    run = _runs(db)[0]
    assert (run.command, run.rc) == ("reject", 2)
    assert run.details == {"reject": {"sink": "team", "document_ids": [base_doc],
                                      "failed": [base_doc]}}

    calls = team.calls
    assert main(["sync", "--replay", "--sink", "team", "--config", str(cfg)]) == 0
    assert team.calls == calls                              # the gate saw it: not delivered

    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == f"rejected {base_doc}: removed from team"
    assert team.deleted == [base_doc] and team.docs == {}
    assert _status(db, base_doc) == "rejected"
    run = _runs(db)[0]
    assert (run.command, run.rc) == ("reject", 0)
    assert run.details == {"reject": {"sink": "team", "document_ids": [base_doc], "failed": []}}


def test_reject_and_delete_before_the_bank_exists(tmp_path, monkeypatch, capsys):
    """The real Hindsight sinks before any delivery: Hindsight answers 404 "Bank … not found"
    to every listing of a bank it has not created yet. reject and delete --yes go through (there
    is nothing to remove), instead of failing on the open-operations check."""
    from tests.cli_helpers import fake_bank

    db, cfg, base_doc, lora_doc = _ssot(tmp_path)
    bank = fake_bank(monkeypatch)
    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"rejected {base_doc}: removed from team"]
    assert _status(db, base_doc) == "rejected"
    assert main(["delete", lora_doc, "--yes", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == ["  main: deleted", "  team: deleted"]
    assert bank.docs == {} and set(bank.deletes) == {"team", "knowledge"}


def test_reject_on_a_sink_without_delete_says_a_delivered_copy_stays(tmp_path, monkeypatch,
                                                                      capsys):
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    sinks["team"] = NoDeleteSink("team")
    capsys.readouterr()
    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"rejected {base_doc}: team cannot delete; a delivered copy stays"]
    assert _status(db, base_doc) == "rejected"


def test_a_misspelled_approval_key_stops_every_command_with_rc2(tmp_path, monkeypatch, capsys):
    """`aproval` must not turn the team sink into an auto sink that delivers every chat."""
    db, cfg, sinks, base_doc, _ = _two_sinks(tmp_path, monkeypatch)
    cfg.write_text(cfg.read_text(encoding="utf-8").replace('approval = "manual"',
                                                           'aproval = "manual"'),
                   encoding="utf-8")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.startswith(
        "config error: [sinks.team]: unknown key(s): aproval; valid: ")
    assert sinks["team"].calls == 0 and sinks["main"].calls == 0


# --- another wiki, copying from the home wiki (spec §5.5.5) ------------------------------------

_AUTHOR = "Ada Example"
_WIKIS = """
[sinks.own]
provider = "wiki"
repo = "own"
home = true

[sinks.team]
provider = "wiki"
repo = "team"
approval = "manual"
"""
# A hand correction of the summary in a chat file: (the text as rendered, the corrected text).
_CORRECTION = ("Prose, 150-400 words, chronological within the chat.",
               "Corrected by hand: the export runs over the API.")


def _wikis(tmp_path, monkeypatch):
    """An SSOT holding BASE, enriched on ai/topic-layer (a candidate: no page, no LLM call), and
    LORA, not enriched; the git repos `own` (the home wiki, approval "auto") and `team`
    (approval "manual"); a spine.toml with author _AUTHOR, both wikis and [enrich].
    Every LLM client is a FakeChatClient without replies, kept in the returned list:
    (db, cfg, own, team, base_doc, lora_doc, clients)."""
    from tests.fakes import FakeChatClient
    from tests.wiki_helpers import init_repo, write_wiki_settings
    db = tmp_path / "a.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (base_doc,) = log.document_ids()
    ingest_copy(LORA, source="perplexity", log=log, now=ING)
    (lora_doc,) = set(log.document_ids()) - {base_doc}
    put_enrichment(db, log, base_doc, topics=("ai/topic-layer",))
    log.close()
    own = write_wiki_settings(init_repo(tmp_path / "own"))
    team = write_wiki_settings(init_repo(tmp_path / "team"))
    cfg = tmp_path / "spine.toml"
    cfg.write_text(f'db = "{db}"\nauthor = "{_AUTHOR}"\n' + _WIKIS + enrich_beside(tmp_path),
                   encoding="utf-8")
    clients = []
    monkeypatch.setattr(wiring, "build_llm_client",
                        lambda config: clients.append(FakeChatClient([])) or clients[-1])
    return db, cfg, own, team, base_doc, lora_doc, clients


def _show(cfg, doc, capsys) -> str:
    capsys.readouterr()
    assert main(["approvals", "--sink", "team", "--show", doc, "--config", str(cfg)]) == 0
    return capsys.readouterr().out


@needs_git
def test_show_for_a_team_wiki_prints_the_home_file_with_author(tmp_path, monkeypatch, capsys):
    """`spine approvals --show` for another wiki prints the copy it would get: the home wiki's
    chat file, a hand edit included, its author line `spine:<author>`; the sync after `spine
    approve` writes exactly that. Showing writes nothing."""
    from tests.wiki_helpers import commits
    db, cfg, own, team, base_doc, _, clients = _wikis(tmp_path, monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    home_file = chat_files(own)[base_doc]
    edited = text(home_file) + "My own note.\n"
    home_file.write_bytes(edited.encode("utf-8"))
    before = commits(team)
    shown = _show(cfg, base_doc, capsys)
    assert shown == edited and f'author: "spine:{_AUTHOR}"' in shown
    assert commits(team) == before and chat_files(team) == {}
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert text(chat_files(team)[base_doc]) == shown
    assert all(client.calls == [] for client in clients)


@needs_git
def test_show_and_approve_say_what_a_chat_waits_for(tmp_path, monkeypatch, capsys):
    """While the home wiki has no file of a chat's current state, `--show` says
    `(not in the home wiki yet: <reason>)` and `approve` `(not in the home wiki yet)`; a chat
    whose enrichment is not current waits for that (the gate's order), never for the home wiki,
    as before. Nothing is written into the team wiki."""
    db, cfg, own, team, base_doc, lora_doc, clients = _wikis(tmp_path, monkeypatch)
    assert _show(cfg, base_doc, capsys) == (
        f"(not in the home wiki yet: {base_doc}: no chat file in the home wiki yet)\n")
    assert _show(cfg, lora_doc, capsys) == (
        f"(not summarized yet: {lora_doc}: no enrichment to write)\n")
    assert main(["approve", base_doc, lora_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"approved {base_doc}  {chat_title(db, base_doc)}  (not in the home wiki yet)",
        f"approved {lora_doc}  {chat_title(db, lora_doc)}  (not summarized yet)",
        "next sync delivers 0 chat(s) to team"]

    # The home wiki gets BASE; then BASE grows: first its enrichment is stale, then (enriched
    # again) the home wiki's file is of the older state.
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)
    log.close()
    assert _show(cfg, base_doc, capsys) == (
        f"(not summarized yet: {base_doc}: the stored enrichment is not current)\n")
    enrich_now(db, ("ai",), base_doc)
    assert _show(cfg, base_doc, capsys) == (
        f"(not in the home wiki yet: {base_doc}: the home wiki's chat file is of an older "
        f"state of the chat)\n")
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0].endswith("  (not in the home wiki yet)")
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    assert _show(cfg, base_doc, capsys) == text(chat_files(own)[base_doc])
    assert chat_files(team) == {} and all(client.calls == [] for client in clients)


@needs_git
def test_a_correction_reaches_a_manual_team_wiki_without_approval(tmp_path, monkeypatch,
                                                                  capsys):
    """With approval = "manual": a correction in the home wiki of a chat that did
    not change reaches the team wiki with the next sync, without a new approval (the chat stays
    approved, nothing waits for a decision) and without an LLM call; a second sync changes
    nothing."""
    from tests.wiki_helpers import commits, git
    db, cfg, own, team, base_doc, _, clients = _wikis(tmp_path, monkeypatch)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    home_file, copy = chat_files(own)[base_doc], chat_files(team)[base_doc]
    corrected = text(home_file).replace(*_CORRECTION)
    assert corrected != text(home_file)
    home_file.write_bytes(corrected.encode("utf-8"))
    git(own, "commit", "-q", "-am", "my correction")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if "await approval" in line] == []
    (team_finish,) = [line for line in out[out.index("--- sink: team ---"):]
                      if line.startswith("  finish: ")]
    assert " chats_synced=1 " in team_finish and team_finish.endswith(" committed=True")
    assert text(copy) == corrected
    assert _status(db, base_doc) == "approved"
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == ["0 open for team"]
    before = commits(team)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert " chats_synced=0 " in capsys.readouterr().out
    assert commits(team) == before
    assert all(client.calls == [] for client in clients)


@needs_git
def test_a_grown_chat_waits_for_a_new_approval_in_the_team_wiki(tmp_path, monkeypatch, capsys):
    """End to end: a shared chat grows, the home wiki writes its new state, and
    the team wiki (approval = "manual") keeps the old copy, also through the sync at the end of
    the run, until the chat is approved again; `--show` shows the new copy (a hand edit of the
    home wiki's new file included) before that."""
    from tests.wiki_helpers import commits
    db, cfg, own, team, base_doc, _, clients = _wikis(tmp_path, monkeypatch)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    copy = chat_files(team)[base_doc]
    old = text(copy)
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)
    put_enrichment(db, log, base_doc, topics=("ai/topic-layer",))
    log.close()
    team_commits = commits(team)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "  1 conversation(s) await approval: spine approvals --sink team" in out
    (team_finish,) = [line for line in out[out.index("--- sink: team ---"):]
                      if line.startswith("  finish: ")]
    assert " chats_synced=0 " in team_finish and team_finish.endswith(" committed=False")
    home_file = chat_files(own)[base_doc]
    assert text(copy) == old != text(home_file)
    assert commits(team) == team_commits and _status(db, base_doc) == "changed"

    edited = text(home_file) + "My own note.\n"
    home_file.write_bytes(edited.encode("utf-8"))
    shown = _show(cfg, base_doc, capsys)
    assert shown == edited
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    team_out = capsys.readouterr().out.splitlines()
    team_out = team_out[team_out.index("--- sink: team ---"):]
    assert f"{base_doc} -> 1 items" in "\n".join(team_out)        # LORA still waits
    assert text(copy) == shown
    assert all(client.calls == [] for client in clients)


@needs_git
def test_reject_removes_only_the_copy(tmp_path, monkeypatch, capsys):
    """`spine reject --sink team` removes the copy from the team wiki only: the home wiki's file
    stays, and no later sync brings the copy back (the sync at the end of a run creates no
    file)."""
    from tests.wiki_helpers import commits
    db, cfg, own, team, base_doc, _, clients = _wikis(tmp_path, monkeypatch)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    home_text = text(chat_files(own)[base_doc])
    capsys.readouterr()
    assert main(["reject", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"rejected {base_doc}: removed from team"]
    assert chat_files(team) == {} and commits(team)[0] == "spine: delete 1 chat file(s)"
    assert text(chat_files(own)[base_doc]) == home_text
    assert main(["sync", "--replay", "--config", str(cfg)]) == 0
    assert chat_files(team) == {} and set(chat_files(own)) == {base_doc}


# --- a summary sink: a Hindsight bank that gets the home wiki's chat files (content = "summary") --

_SUMMARY_SINKS = """
[sinks.own]
provider = "wiki"
repo = "own"

[hindsight.team]
url = "http://h"
[sinks.team]
provider = "hindsight"
hindsight = "team"
bank = "team"
content = "summary"
approval = "manual"
with_author = true
"""


def _summary(tmp_path, monkeypatch):
    """An SSOT holding BASE, enriched on garden (its topic garden/topic-layer stays a candidate:
    no page, no LLM call), and LORA, not enriched; the git repo `own` (the home wiki); a
    spine.toml with author _AUTHOR, the home wiki, the summary sink `team` (approval "manual",
    with_author) and [enrich]; a FakeBank for every Hindsight request. Every LLM client is a
    FakeChatClient without replies, kept in the returned list:
    (db, cfg, own, bank, base_doc, lora_doc, clients)."""
    from tests.fakes import FakeChatClient
    from tests.cli_helpers import fake_bank
    from tests.wiki_helpers import init_repo, write_wiki_settings
    db = tmp_path / "a.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (base_doc,) = log.document_ids()
    ingest_copy(LORA, source="perplexity", log=log, now=ING)
    (lora_doc,) = set(log.document_ids()) - {base_doc}
    put_enrichment(db, log, base_doc, tags=("garden",), topics=("garden/topic-layer",))
    log.close()
    own = write_wiki_settings(init_repo(tmp_path / "own"))
    cfg = tmp_path / "spine.toml"
    cfg.write_text(f'db = "{db}"\nauthor = "{_AUTHOR}"\n' + _SUMMARY_SINKS
                   + enrich_beside(tmp_path), encoding="utf-8")
    clients = []
    monkeypatch.setattr(wiring, "build_llm_client",
                        lambda config: clients.append(FakeChatClient([])) or clients[-1])
    return db, cfg, own, fake_bank(monkeypatch), base_doc, lora_doc, clients


@needs_git
def test_show_of_a_summary_sink_prints_the_document_it_would_get(tmp_path, monkeypatch, capsys):
    """`spine approvals --show` for a summary sink prints its one document: `<chat id>#summary`,
    the summary's context with the author, the chat's newest turn, its tags and the body of the
    home wiki's chat file (a hand correction there included), as it is, without a blank line
    after it. Showing contacts no bank; the sync after `spine approve` sends exactly that."""
    from spine.sink.render import summary_context
    from spine.wiki.chatfile import chat_file_body
    db, cfg, own, bank, base_doc, _, clients = _summary(tmp_path, monkeypatch)
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    home_file = chat_files(own)[base_doc]
    corrected = text(home_file).replace(*_CORRECTION)
    assert corrected != text(home_file)
    home_file.write_bytes(corrected.encode("utf-8"))
    log = EventLog(db)
    events = log.events_for_document(base_doc)
    log.close()
    title, ts, body = (events[0].meta.get("title"), max(event.ts for event in events),
                       chat_file_body(corrected))
    assert body.endswith("\n") and _CORRECTION[1] in body
    assert _show(cfg, base_doc, capsys) == (
        f"=== {base_doc}#summary ===\ncontext: {summary_context(_AUTHOR, title)}\n"
        f"timestamp: {ts}\ntags: garden\n\n{body}")
    assert bank.requests == []
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert bank.posts["team"] == [{
        "content": body, "document_id": f"{base_doc}#summary",
        "context": summary_context(_AUTHOR, title), "timestamp": ts, "tags": ["garden"]}]
    assert all(client.calls == [] for client in clients)


@needs_git
def test_show_for_a_manual_home_wiki_takes_a_result_of_an_older_shape(tmp_path, capsys):
    """A stored result from before a field was added (ENRICH_VERSION 7 has no `user_questions`)
    is stale: `--show` for a home wiki with approval = "manual" says so and never fills the
    chat template with it, which would be a KeyError."""
    db, cfg = tmp_path / "a.db", tmp_path / "spine.toml"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    old = put_enrichment(db, log, doc, version=ENRICH_VERSION - 1)
    log.close()
    result = {key: value for key, value in old.result.items() if key != "user_questions"}
    store = EnrichStore(db)
    store.put(dataclasses.replace(old, result=result))
    store.close()
    cfg.write_text(f'db = "{db}"\nauthor = "{_AUTHOR}"\n[sinks.wiki]\nprovider = "wiki"\n'
                   f'repo = "{tmp_path / "wiki"}"\napproval = "manual"\n'
                   + enrich_beside(tmp_path), encoding="utf-8")
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["approvals", "--sink", "wiki", "--show", doc, "--config", str(cfg)]) == 0
    assert capsys.readouterr().out == (
        f"(not summarized yet: {doc}: the stored enrichment is not current)\n")


@needs_git
def test_show_of_a_summary_sink_names_the_enrichment_while_it_waits(tmp_path, monkeypatch,
                                                                    capsys):
    """A chat whose enrichment is not current waits for that, not for the home wiki: `--show`
    names the enrichment's state, as for another wiki — none stored, or a stale one — and never
    a traceback. Nothing is sent."""
    db, cfg, own, bank, base_doc, lora_doc, _ = _summary(tmp_path, monkeypatch)
    assert _show(cfg, lora_doc, capsys) == (
        f"(not summarized yet: {lora_doc}: no enrichment to write)\n")
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)      # the stored enrichment is stale
    log.close()
    assert _show(cfg, base_doc, capsys) == (
        f"(not summarized yet: {base_doc}: the stored enrichment is not current)\n")
    assert bank.requests == []


@needs_git
def test_show_of_a_summary_sink_names_the_home_wiki_while_it_waits(tmp_path, monkeypatch,
                                                                   capsys):
    """A chat whose enrichment is current waits for the home wiki's file of the chat as it is
    now: `--show` gives render_chat's reason (none there yet, one of an older state)."""
    db, cfg, own, bank, base_doc, _, _ = _summary(tmp_path, monkeypatch)
    assert _show(cfg, base_doc, capsys) == (
        f"(not in the home wiki yet: {base_doc}: no chat file in the home wiki yet)\n")
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)
    log.close()
    enrich_now(db, ("garden",), base_doc)                          # current again; home is older
    assert _show(cfg, base_doc, capsys) == (
        f"(not in the home wiki yet: {base_doc}: the home wiki's chat file is of an older state "
        f"of the chat)\n")
    assert bank.requests == []


@needs_git
def test_the_lines_of_a_waiting_chat_hold_their_codes(tmp_path, monkeypatch):
    """preview's line for a chat that waits holds the code of what it waits for and, after it,
    the code of why: the app's chat page shows both in its language."""
    from spine import approval_view
    from spine.config import load_config
    from spine.messages import messages_of
    db, cfg, own, bank, base_doc, lora_doc, _ = _summary(tmp_path, monkeypatch)

    def codes(doc):
        (text,) = approval_view.preview(load_config(cfg), "team", db, doc)
        return [message.code for message in messages_of(text)]

    assert codes(lora_doc) == ["preview.not_summarized", "chat.no_enrichment"]
    assert codes(base_doc) == ["preview.not_in_home", "chat_file.missing"]
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now=ING)      # the stored enrichment is stale
    log.close()
    assert codes(base_doc) == ["preview.not_summarized", "chat.enrichment_stale"]


@needs_git
def test_a_summary_chat_that_fails_on_the_home_wiki_keeps_the_reasons_code(tmp_path, monkeypatch,
                                                                           capsys):
    """A chat the gate lets through while the home wiki has no file of it (a race: the gate's
    HomeWikiCurrent holds it back otherwise) fails in render_chat. With SPINE_MESSAGES=json (the
    app) its FAILED line follows the JSON line of the reason's code, and the run record keeps
    the code for the overview (recorded_text)."""
    from spine.messages import messages_of, recorded_text
    from spine.sink.preconditions import HomeWikiCurrent
    db, cfg, own, bank, base_doc, _, _ = _summary(tmp_path, monkeypatch)
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    monkeypatch.setattr(HomeWikiCurrent, "ready", lambda self, document_id: True)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 2
    reason = f"{base_doc}: no chat file in the home wiki yet"
    assert_said(capsys.readouterr().out, "chat_file.missing", f"  FAILED {base_doc}: {reason}")
    assert not bank.posts.get("team")                              # nothing sent
    run = _runs(db)[0]
    (failed,) = run.details["sinks"]["team"]["failed"]
    assert failed == [base_doc, reason]
    assert [m.code for m in messages_of(recorded_text(reason, run.details["messages"]))] == [
        "chat_file.missing"]


@needs_git
def test_approve_for_a_summary_sink_marks_a_chat_that_waits_for_the_home_wiki(tmp_path,
                                                                              monkeypatch,
                                                                              capsys):
    """`spine approve` takes a chat that waits for the home wiki and marks it, one that waits for
    its enrichment as before; the next full sync runs the home wiki first and so delivers the
    first one."""
    db, cfg, own, bank, base_doc, lora_doc, _ = _summary(tmp_path, monkeypatch)
    capsys.readouterr()
    assert main(["approve", base_doc, lora_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"approved {base_doc}  {chat_title(db, base_doc)}  (not in the home wiki yet)",
        f"approved {lora_doc}  {chat_title(db, lora_doc)}  (not summarized yet)",
        "next sync delivers 0 chat(s) to team"]
    assert bank.requests == []
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [item["document_id"] for item in bank.posts["team"]] == [f"{base_doc}#summary"]
