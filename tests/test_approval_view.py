# tests/test_approval_view.py
import json
import sqlite3
from pathlib import Path

import pytest

from spine import approval_view, wiring
from spine.approval_view import ApprovalChat, ApprovalError, SinkError
from spine.approvals import ApprovalGate, ApprovalStore
from spine.branches import enumerate_branches
from spine.cli import main
from spine.config import load_config
from spine.enrich import EnrichStore
from spine.ingest import ingest_path
from spine.log import EventLog, document_title
from spine.sink.radar import RadarSink
from spine.sink.render import render_branch
from tests.cli_helpers import enrich_now
from tests.enrich_helpers import put_enrichment
from tests.helpers import needs_git

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"   # BASE, grown
FORK = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-3.md"   # BASE, forked
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
LATER = "2026-11-15T00:00:00+00:00"

_SINKS = """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"

[[sink]]
name = "team"
provider = "hindsight"
base_url = "http://x"
bank = "team"
approval = "manual"
"""


def _ssot(tmp_path, sinks=_SINKS, extra=""):
    """An SSOT holding BASE and LORA, written by an EventLog alone (so it has the events tables
    and no other), and the config of `sinks` with `extra` appended (_config): (cfg, db, base,
    lora)."""
    db = tmp_path / "a.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now=ING)
    (base,) = log.document_ids()
    ingest_path(LORA, source="perplexity", log=log, now=ING)
    (lora,) = set(log.document_ids()) - {base}
    log.close()
    return _config(tmp_path, db, sinks, extra), db, base, lora


def _config(tmp_path, db, sinks, extra="", name="spine.toml"):
    """The Config of the spine.toml `name` in tmp_path: db `db`, then `sinks` and `extra`."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / name
    path.write_text(f'db = "{db}"\n' + sinks + extra, encoding="utf-8")
    return load_config(path)


def _enrich(tmp_path, areas="ai\nmedical\ngarden\n"):
    """An [enrich] table (to append) whose area list sits next to the spine.toml."""
    (tmp_path / "areas.txt").write_text(areas, encoding="utf-8")
    return '\n[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n'


def _decide(db, doc, decision, sink="team"):
    log, store = EventLog(db), ApprovalStore(db)
    try:
        ApprovalGate(log, store, sink).decide(doc, decision, LATER)
    finally:
        store.close()
        log.close()


def _ingest(db, path):
    log = EventLog(db)
    try:
        ingest_path(path, source="perplexity", log=log, now=ING)
    finally:
        log.close()


def _title(db, doc):
    log = EventLog(db)
    try:
        first = log.events_for_document(doc)[0]
        return document_title(first.meta, first.content)
    finally:
        log.close()


def _read_only(db) -> sqlite3.Connection:
    return sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)


def _dump(db) -> list[str]:
    """The whole database as SQL (schema and rows), read without writing."""
    con = _read_only(db)
    try:
        return list(con.iterdump())
    finally:
        con.close()


def _tables(db) -> set[str]:
    con = _read_only(db)
    try:
        return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = "
                                              "'table'")}
    finally:
        con.close()


def _ids(chats):
    return [chat.document_id for chat in chats]


def test_list_chats_gives_the_open_chats_newest_first_and_the_decided_ones_on_request(tmp_path):
    cfg, db, base, lora = _ssot(tmp_path)
    log = EventLog(db)
    newest_first = [info.document_id for info in log.document_overview()]
    log.close()
    chats = approval_view.list_chats(cfg, "team", db)
    assert _ids(chats) == newest_first and len(chats) == 2
    assert chats[newest_first.index(base)] == ApprovalChat(base, "perplexity", ING, 4, "new",
                                                           _title(db, base))
    assert all(chat.is_open for chat in chats)

    _decide(db, base, "approved")
    _decide(db, lora, "rejected")
    assert approval_view.list_chats(cfg, "team", db) == []
    decided = approval_view.list_chats(cfg, "team", db, include_decided=True)
    assert {c.document_id: c.status for c in decided} == {base: "approved", lora: "rejected"}
    assert not any(chat.is_open for chat in decided)
    assert _ids(approval_view.list_chats(cfg, "team", db, include_decided=True,
                                         match="LoRA")) == [lora]
    assert approval_view.list_chats(cfg, "team", db, include_decided=True,
                                    source="chatgpt") == []

    _ingest(db, GROW)                                 # the approved chat grows: asked again
    (changed,) = approval_view.list_chats(cfg, "team", db)
    assert (changed.document_id, changed.status, changed.n_events) == (base, "changed", 6)
    assert changed.is_open


def test_list_chats_leaves_out_deleted_deferred_and_excluded_chats(tmp_path):
    """Only a chat sync would deliver once approved is listed (gate "unapproved" or "deliver"):
    one the tags filter routes elsewhere, one waiting for its enrichment and one on the delete
    list are not."""
    cfg, db, base, lora = _ssot(tmp_path, extra='tags = ["garden"]\n' + _enrich(tmp_path))
    enrich_now(db, ("garden",), base)
    enrich_now(db, ("medical",), lora)
    assert _ids(approval_view.list_chats(cfg, "team", db, include_decided=True)) == [base]
    assert approval_view.open_counts(cfg, db) == {"team": 1}

    enrich_now(db, ("garden",), lora)
    log = EventLog(db)
    log.mark_deleted(lora, [lora], LATER)
    log.close()
    _ingest(db, GROW)                                 # base's enrichment is stale now
    assert approval_view.list_chats(cfg, "team", db, include_decided=True) == []
    assert approval_view.open_counts(cfg, db) == {"team": 0}


def test_errors_carry_the_messages_of_spine_approvals(tmp_path):
    cfg, db, base, lora = _ssot(tmp_path)
    for call in (lambda name: approval_view.list_chats(cfg, name, db),
                 lambda name: approval_view.preview(cfg, name, db, base)):
        with pytest.raises(ApprovalError) as raised:
            call("main")
        assert str(raised.value) == ('sink \'main\' has approval = "auto"; only sinks with '
                                     'approval = "manual" take approvals')
        assert not isinstance(raised.value, SinkError)
        with pytest.raises(ApprovalError, match=r"^unknown sink 'nope'; defined: main, team$"):
            call("nope")

    with pytest.raises(ApprovalError) as raised:
        approval_view.preview(cfg, "team", db, "perplexity:nope")
    assert str(raised.value) == "unknown document: perplexity:nope"
    log = EventLog(db)
    log.mark_deleted(lora, [lora], LATER)
    log.close()
    with pytest.raises(ApprovalError) as raised:
        approval_view.preview(cfg, "team", db, lora)
    assert str(raised.value) == f"{lora} is deleted"


def test_a_sink_that_cannot_be_gated_is_a_sink_error(tmp_path):
    """wiring's message as it is: `spine approvals` prints it without its command; the open
    count of such a sink is None, the others are counted."""
    sinks = _SINKS.replace('bank = "team"\napproval = "manual"\n',
                           'bank = "team"\napproval = "manual"\ntags = ["nope"]\n')
    sinks += '\n[[sink]]\nname = "radar"\nprovider = "radar"\nbase_url = "http://r"\n'
    sinks += 'bank = "r"\napproval = "manual"\n'
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks, extra=_enrich(tmp_path))
    message = ("sink 'team': tags filter names unknown area(s): nope; areas: ai, medical, "
               "garden")
    with pytest.raises(SinkError) as raised:
        approval_view.list_chats(cfg, "team", db)
    assert str(raised.value) == message
    with pytest.raises(SinkError) as raised:
        approval_view.preview(cfg, "team", db, base)
    assert str(raised.value) == message
    assert approval_view.open_counts(cfg, db) == {"team": None, "radar": 2}

    no_enrich = _config(tmp_path, db, (
        '\n[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\napproval = "manual"\n'),
        name="wiki.toml")
    with pytest.raises(SinkError) as raised:
        approval_view.list_chats(no_enrich, "wiki", db)
    assert str(raised.value) == ("sink 'wiki': needs summary, topics from the enrichment but "
                                 "no [enrich] is configured (non-LLM mode)")


def test_listing_reads_nothing_of_the_sink_but_the_preview_builds_it(tmp_path):
    """Listing gates as sync does without building the sink, so a key that cannot be read does
    not stop it; the preview builds the sink and names the key's source."""
    sinks = _SINKS + 'api_key_file = "no-such-key"\n'
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks)
    assert sorted(_ids(approval_view.list_chats(cfg, "team", db))) == sorted([base, lora])
    assert approval_view.open_counts(cfg, db) == {"team": 2}
    for call in (lambda: approval_view.preview(cfg, "team", db, base),
                 lambda: approval_view.list_chats(cfg, "team", db, build_sink=True)):
        with pytest.raises(SinkError) as raised:
            call()
        assert str(raised.value).startswith("sink 'team': the api_key file ")
        assert str(raised.value).endswith(
            "no-such-key' cannot be read (No such file or directory)")


@needs_git
def test_listing_checks_the_home_wiki_it_reads_but_not_the_sinks_own_repo(tmp_path):
    """Another wiki gates on the home wiki's chat files: a home wiki repo runner_for would refuse
    is a SinkError for the listing too (open count None); the sink's own repo is not looked at
    unless the sink is built."""
    from tests.wiki_helpers import init_repo
    sinks = ('\n[[sink]]\nname = "own"\nprovider = "wiki"\nrepo = "own"\nhome = true\n'
             '\n[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "team"\napproval = "manual"\n')
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks, extra=_enrich(tmp_path))
    own = tmp_path / "own"
    message = (f"sink 'team': the home wiki 'own': wiki repo {own} does not exist (git init or "
               f"clone it first)")
    with pytest.raises(SinkError) as raised:
        approval_view.list_chats(cfg, "team", db)
    assert str(raised.value) == message
    assert approval_view.open_counts(cfg, db) == {"team": None}

    init_repo(own)                                    # team's own repo is still missing
    assert approval_view.list_chats(cfg, "team", db) == []       # nothing enriched: all wait
    assert approval_view.open_counts(cfg, db) == {"team": 0}
    with pytest.raises(SinkError) as raised:
        approval_view.list_chats(cfg, "team", db, build_sink=True)
    assert str(raised.value) == (f"sink 'team': wiki repo {tmp_path / 'team'} does not exist "
                                 f"(git init or clone it first)")


def test_readonly_writes_nothing_and_needs_no_write_lock(tmp_path):
    """With readonly the SSOT is only read, also while another process holds its write lock: no
    table is made (a missing approvals or enrichments table reads as empty), no row written."""
    cfg, db, base, lora = _ssot(tmp_path)
    with_enrich = _config(tmp_path, db, _SINKS, _enrich(tmp_path), name="enrich.toml")
    before = _dump(db)
    assert _tables(db) == {"events", "deleted_documents", "sqlite_sequence"}
    writer = sqlite3.connect(db)
    writer.execute("BEGIN IMMEDIATE")                 # a CLI run writing meanwhile
    try:
        chats = approval_view.list_chats(cfg, "team", db, include_decided=True, readonly=True)
        assert {chat.status for chat in chats} == {"new"} and len(chats) == 2
        assert approval_view.open_counts(cfg, db) == {"team": 2}
        (text,) = approval_view.preview(cfg, "team", db, base, readonly=True)
        assert text.startswith(f"=== {base} ===\n") and "\ntags: (none)\n" in text
        # With [enrich] the sink waits for a current enrichment: none in a file without the table.
        assert approval_view.list_chats(with_enrich, "team", db, readonly=True) == []
        assert approval_view.open_counts(with_enrich, db) == {"team": 0}
        (text,) = approval_view.preview(with_enrich, "team", db, base, readonly=True)
        assert "\ntags: (waiting for the enrichment)\n" in text
    finally:
        writer.rollback()
        writer.close()
    assert _dump(db) == before


def test_open_counts_counts_the_open_chats_of_every_manual_sink(tmp_path):
    sinks = _SINKS + ('\n[[sink]]\nname = "radar"\nprovider = "radar"\nbase_url = "http://r"\n'
                      'bank = "r"\napproval = "manual"\n')
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks, extra=_enrich(tmp_path))
    enrich_now(db, ("ai",), base)                     # team waits for lora's enrichment
    _decide(db, base, "approved", sink="radar")
    counts = approval_view.open_counts(cfg, db)
    assert counts == {"team": 1, "radar": 1} and list(counts) == ["team", "radar"]
    for name, n in counts.items():
        assert n == len(approval_view.list_chats(cfg, name, db))

    missing = tmp_path / "missing.db"
    without = _config(tmp_path, missing, _SINKS.replace('approval = "manual"\n', ""),
                      name="auto.toml")
    assert approval_view.open_counts(without, missing) == {}      # no manual sink: no database
    assert not missing.exists()


def test_preview_gives_each_item_as_spine_approvals_show_prints_it(tmp_path, monkeypatch):
    """One text per item (branch), each ending in a newline: a document with its header lines,
    an item of a sink's own shape as JSON."""
    sinks = _SINKS + ('\n[[sink]]\nname = "radar"\nprovider = "radar"\nbase_url = "http://r"\n'
                      'bank = "r"\napproval = "manual"\n')
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks)
    log = EventLog(db)
    (branch,) = enumerate_branches(log.events_for_document(base))
    log.close()
    plain = render_branch(branch)
    assert approval_view.preview(cfg, "team", db, base) == [
        f"=== {base} ===\ncontext: {plain.context}\ntimestamp: {plain.timestamp}\n"
        f"tags: (none)\n\n{plain.content}\n"]
    assert approval_view.preview(cfg, "radar", db, base) == [
        json.dumps(RadarSink("http://r", "r").render(branch), ensure_ascii=False, indent=2)
        + "\n"]

    _ingest(db, GROW)
    _ingest(db, FORK)                                 # grown, then forked: two branches
    texts = approval_view.preview(cfg, "team", db, base)
    assert len(texts) == 2 and all(text.endswith("\n") for text in texts)
    assert [text.splitlines()[0] for text in texts][0] == f"=== {base} ==="


@needs_git
def test_gate_runner_decides_as_the_built_runner(tmp_path, monkeypatch):
    """The runner listing gates with (no sink built) gives every chat the verdict of the runner
    sync builds, for every provider: the home wiki, another wiki, a summary sink, a Hindsight
    sink with a tags filter and a radar; before and after the home wiki has a chat file."""
    from spine.enrich.llm import FakeChatClient
    from tests.wiki_helpers import init_repo
    monkeypatch.setattr(wiring, "build_llm_client", lambda config: FakeChatClient([]))
    sinks = """
[[sink]]
name = "own"
provider = "wiki"
repo = "own"
home = true

[[sink]]
name = "team"
provider = "wiki"
repo = "team"
approval = "manual"

[[sink]]
name = "summary"
provider = "hindsight"
base_url = "http://h"
bank = "summary"
content = "summary"
approval = "manual"

[[sink]]
name = "garden"
provider = "hindsight"
base_url = "http://h"
bank = "garden"
tags = ["garden"]
approval = "manual"

[[sink]]
name = "radar"
provider = "radar"
base_url = "http://r"
bank = "r"
"""
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks, extra=_enrich(tmp_path))
    init_repo(tmp_path / "own")
    init_repo(tmp_path / "team")
    log = EventLog(db)
    put_enrichment(db, log, base, areas=("garden",), topics=("garden/topic-layer",))
    log.close()
    _decide(db, base, "approved", sink="team")

    def verdicts(gate):
        log, enrich, approvals = EventLog(db), EnrichStore(db), ApprovalStore(db)
        areas, area_error = wiring.area_list(cfg.enrich)
        try:
            found = {}
            for name, sink_cfg in cfg.sinks.items():
                if gate:
                    runner, error = wiring.gate_runner(
                        cfg, sink_cfg, log=log, enrich_store=enrich, approval_store=approvals,
                        areas=areas, area_error=area_error)
                else:
                    _, runner, error = wiring.runner_for(
                        cfg, sink_cfg, None, log=log, cursor=None, enrich_store=enrich,
                        approval_store=approvals, areas=areas, area_error=area_error)
                assert error is None
                found[name] = {doc: runner.gate(doc) for doc in (base, lora)}
            return found
        finally:
            approvals.close()
            enrich.close()
            log.close()

    before = verdicts(gate=False)
    assert before["team"][base].waiting == ("home wiki",)
    assert verdicts(gate=True) == before
    assert main(["sync", "--sink", "own", "--config", str(tmp_path / "spine.toml")]) == 0
    after = verdicts(gate=False)
    assert after["team"][base].kind == "deliver" and after["summary"][base].kind == "unapproved"
    assert verdicts(gate=True) == after
