# tests/test_approval_view.py
import json
import sqlite3
from pathlib import Path

import pytest

from spine import approval_view
from spine.approval_view import ApprovalChat, ApprovalError, SinkError
from spine.approvals import ApprovalGate, ApprovalStore
from spine.branches import enumerate_branches
from spine.cli import main
from spine.config import load_config
from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore, is_current
from spine.ingest import ingest_path
from spine.log import EventLog, content_fingerprint, document_title
from spine.sink.radar import RadarSink
from spine.sink.render import render_branch
from tests.cli_helpers import enrich_now
from tests.enrich_helpers import put_enrichment
from tests.helpers import ingest_copy

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"   # BASE, grown
FORK = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-3.md"   # BASE, forked
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"
FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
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
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (base,) = log.document_ids()
    ingest_copy(LORA, source="perplexity", log=log, now=ING)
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
        ingest_copy(path, source="perplexity", log=log, now=ING)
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
                                                           _title(db, base), None)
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


def _enriched_base(tmp_path, title="Perplexity-Export einrichten"):
    """_ssot with an enrichment of base titled `title` (the sinks take no [enrich], so both
    chats stay listed): (cfg, db, base, lora)."""
    cfg, db, base, lora = _ssot(tmp_path)
    log = EventLog(db)
    try:
        put_enrichment(db, log, base, title=title)
    finally:
        log.close()
    return cfg, db, base, lora


def _titles(chats):
    """{document_id: (title, summary_title)} of `chats`."""
    return {c.document_id: (c.title, c.summary_title) for c in chats}


def test_list_chats_gives_a_chat_its_own_title_and_its_enrichment_title(tmp_path):
    cfg, db, base, lora = _enriched_base(tmp_path)
    chats = _titles(approval_view.list_chats(cfg, "team", db))
    assert chats[base] == (_title(db, base), "Perplexity-Export einrichten")
    assert chats[lora] == (_title(db, lora), None)


def test_list_chats_shows_an_enrichment_title_on_one_line(tmp_path):
    """`spine approvals` prints one line per chat: an enrichment title's whitespace runs,
    newlines included, become one space, as in a chat's own title."""
    cfg, db, base, lora = _enriched_base(tmp_path, title="Perplexity-Export\n  einrichten ")
    chats = _titles(approval_view.list_chats(cfg, "team", db))
    assert chats[base] == (_title(db, base), "Perplexity-Export einrichten")


def test_list_chats_gives_the_enrichment_title_also_when_it_is_stale(tmp_path):
    """A stale enrichment's title is still given (a readable title while a new one is due):
    base's chat grew after its enrichment (another content fingerprint), lora's enrichment was
    made with an older ENRICH_VERSION."""
    cfg, db, base, lora = _enriched_base(tmp_path)
    log = EventLog(db)
    try:
        put_enrichment(db, log, lora, title="LoRA-Anleitung", version=ENRICH_VERSION - 1)
    finally:
        log.close()
    _ingest(db, GROW)
    log, store = EventLog(db), EnrichStore(db)
    try:
        for doc in (base, lora):
            fp = content_fingerprint(log.event_ids_for_document(doc))
            assert not is_current(store.get(doc), fp)
    finally:
        store.close()
        log.close()
    chats = _titles(approval_view.list_chats(cfg, "team", db))
    assert chats == {base: (_title(db, base), "Perplexity-Export einrichten"),
                     lora: (_title(db, lora), "LoRA-Anleitung")}


def test_list_chats_matches_both_titles_and_the_document_id(tmp_path):
    cfg, db, base, lora = _enriched_base(tmp_path)
    own = _title(db, base)[:20]                       # only in the chat's own title
    assert own.casefold() not in "Perplexity-Export einrichten".casefold()
    assert _ids(approval_view.list_chats(cfg, "team", db, match="EXPORT EINRICHTEN")) == [base]
    assert _ids(approval_view.list_chats(cfg, "team", db, match=base)) == [base]
    assert _ids(approval_view.list_chats(cfg, "team", db, match=own.upper())) == [base]


def test_list_chats_titles_fall_back_without_an_enrichment_table(tmp_path):
    cfg, db, base, lora = _ssot(tmp_path)             # events tables only
    chats = approval_view.list_chats(cfg, "team", db, readonly=True)
    assert _titles(chats) == {base: (_title(db, base), None), lora: (_title(db, lora), None)}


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


def test_a_sink_sync_could_not_run_is_refused_as_by_spine_approvals(tmp_path, capsys):
    """List, count and preview build the sink as sync does, as `spine approvals` does: a sink it
    refuses (building it: a key that cannot be read, a wiki repo that is missing) is a SinkError
    with the message `spine approvals` prints, and its open count is that message; the other
    sinks are counted."""
    sinks = _SINKS + ('\n[[sink]]\nname = "radar"\nprovider = "radar"\nbase_url = "http://r"\n'
              'bank = "r"\napproval = "manual"\n'
              '\n[[sink]]\nname = "keyed"\nprovider = "hindsight"\nbase_url = "http://x"\n'
              'bank = "keyed"\napproval = "manual"\napi_key_file = "no-such-key"\n')
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks, extra=_enrich(tmp_path))
    wiki = _config(tmp_path, db, ('\n[[sink]]\nname = "wiki"\nprovider = "wiki"\n'
                                  'repo = "wiki"\napproval = "manual"\n'), name="wiki.toml")
    refused = {
        (tmp_path / "spine.toml", "keyed"): (f"sink 'keyed': the api_key file "
                                             f"{str(tmp_path / 'no-such-key')!r} cannot be read "
                                             f"(No such file or directory)"),
        (tmp_path / "wiki.toml", "wiki"): (f"sink 'wiki': wiki repo {tmp_path / 'wiki'} does not "
                                           f"exist (run spine wiki init)")}
    configs = {tmp_path / "spine.toml": cfg, tmp_path / "wiki.toml": wiki}
    for (path, name), message in refused.items():
        for call in (lambda: approval_view.list_chats(configs[path], name, db),
                     lambda: approval_view.list_chats(configs[path], name, db, readonly=True),
                     lambda: approval_view.preview(configs[path], name, db, base)):
            with pytest.raises(SinkError) as raised:
                call()
            assert str(raised.value) == message
        capsys.readouterr()
        assert main(["approvals", "--sink", name, "--config", str(path)]) == 2
        assert capsys.readouterr().out.splitlines() == [message]
    assert approval_view.open_counts(cfg, db) == {
        "team": 0, "radar": 2, "keyed": refused[tmp_path / "spine.toml", "keyed"]}
    assert approval_view.open_counts(wiki, db) == {"wiki": refused[tmp_path / "wiki.toml", "wiki"]}


def test_a_filter_naming_an_area_in_no_list_still_builds_the_sink(tmp_path):
    """A tags filter naming an area in no area list (say a team removed it from its list) is no
    longer a refusal: list, count and preview build the sink, and the filter works as written —
    the old area still takes the chats whose enrichment carries it."""
    sinks = _SINKS.replace('bank = "team"\napproval = "manual"\n',
                           'bank = "team"\napproval = "manual"\ntags = ["nope"]\n')
    cfg, db, base, lora = _ssot(tmp_path, sinks=sinks, extra=_enrich(tmp_path))
    enrich_now(db, ("nope",), base)
    enrich_now(db, ("ai",), lora)
    assert [chat.document_id for chat in approval_view.list_chats(cfg, "team", db)] == [base]
    assert approval_view.open_counts(cfg, db) == {"team": 1}
    (text,) = approval_view.preview(cfg, "team", db, base)
    assert text.startswith(f"=== {base} ===\n")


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


def test_preview_gives_each_item_as_spine_approvals_show_prints_it(tmp_path):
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


def test_preview_says_none_for_a_chat_without_a_context(tmp_path):
    """A Claude Code chat has no title, and the sink `team` no with_author: its document has no
    context, which HindsightSink leaves out of the entry. The preview says `(none)`, never the
    Python `None`."""
    cfg, db, base, lora = _ssot(tmp_path)
    log = EventLog(db)
    ingest_path(FIX_CLAUDE_CODE / "linear.jsonl", source="claude-code", log=log, now=ING)
    (doc,) = set(log.document_ids()) - {base, lora}
    log.close()
    (text,) = approval_view.preview(cfg, "team", db, doc)
    assert "\ncontext: (none)\n" in text
    assert "context: None" not in text


# --- editable: the summary a chat's approval page lets you correct ---

_EDITABLE_SINKS = """
[[sink]]
name = "home"
provider = "wiki"
repo = "home"
home = true
maintain_pages = false

[[sink]]
name = "team"
provider = "wiki"
repo = "team"
approval = "manual"

[[sink]]
name = "summary"
provider = "hindsight"
base_url = "http://x"
bank = "summary"
content = "summary"
approval = "manual"

[[sink]]
name = "chat"
provider = "hindsight"
base_url = "http://x"
bank = "chat"
approval = "manual"

[[sink]]
name = "radar"
provider = "radar"
base_url = "http://r"
bank = "r"
approval = "manual"
"""


def _home_file(tmp_path, db, doc, body, fingerprint=None) -> Path:
    """The home wiki's (tmp_path/home) chat file of `doc` under its first name, of the chat as it
    is now (or of `fingerprint`), with `body`, CRLF line ends: its path."""
    from spine.wiki.chatfile import chat_paths
    log = EventLog(db)
    try:
        events = log.events_for_document(doc)
    finally:
        log.close()
    fingerprint = fingerprint or content_fingerprint([event.id for event in events])
    path = tmp_path / "home" / chat_paths(doc, min(event.ts for event in events))[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (f'---\nchat_id: "{doc}"\nchat_date: "2026-06-06"\n'
            f'content_fingerprint: "{fingerprint}"\ntopics: ["ai/topic-layer"]\n---\n\n{body}')
    path.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    return path


def test_editable_gives_the_home_wiki_body_and_fingerprint_to_a_sink_of_summaries(tmp_path):
    """Another wiki and a summary sink get the home wiki's chat file: editable gives its body
    (chat_file_body: LF, trimmed, one newline at the end) and its content fingerprint; after an
    edit of the home file, the new text."""
    from spine.wiki.chatfile import replace_body
    cfg, db, base, lora = _ssot(tmp_path, sinks=_EDITABLE_SINKS)
    path = _home_file(tmp_path, db, base, "# Summary\n\nFirst text.\n\n")
    log = EventLog(db)
    fingerprint = content_fingerprint(log.event_ids_for_document(base))
    log.close()
    for name in ("team", "summary"):
        assert approval_view.editable(cfg, name, db, base) == approval_view.Editable(
            "# Summary\n\nFirst text.\n", fingerprint)
    path.write_bytes(replace_body(path.read_bytes().decode("utf-8"),
                                  "# Summary\n\nCorrected.").encode("utf-8"))
    for name in ("team", "summary"):
        assert approval_view.editable(cfg, name, db, base, readonly=True) == (
            approval_view.Editable("# Summary\n\nCorrected.\n", fingerprint))


def test_editable_is_none_for_a_sink_of_transcripts_and_without_a_current_home_file(tmp_path):
    """None for a sink that gets no summary (Hindsight with content "chat", the radar), for a
    chat without a home file, one whose home file is of an older state of the chat, and an
    unknown or deleted chat."""
    cfg, db, base, lora = _ssot(tmp_path, sinks=_EDITABLE_SINKS)
    _home_file(tmp_path, db, base, "Text.\n")
    for name in ("chat", "radar"):
        assert approval_view.editable(cfg, name, db, base) is None
    assert approval_view.editable(cfg, "team", db, base) is not None
    assert approval_view.editable(cfg, "team", db, lora) is None          # no home file
    _home_file(tmp_path, db, lora, "Text.\n", fingerprint="old")
    assert approval_view.editable(cfg, "summary", db, lora) is None       # an older state
    _ingest(db, GROW)                                                       # base grew
    assert approval_view.editable(cfg, "team", db, base) is None
    assert approval_view.editable(cfg, "team", db, "perplexity:nope") is None
    log = EventLog(db)
    log.mark_deleted(lora, [lora], LATER)
    log.close()
    _home_file(tmp_path, db, lora, "Text.\n")
    assert approval_view.editable(cfg, "team", db, lora) is None


def test_editable_refuses_a_sink_that_takes_no_approvals(tmp_path):
    cfg, db, base, lora = _ssot(tmp_path, sinks=_EDITABLE_SINKS)
    with pytest.raises(ApprovalError) as raised:
        approval_view.editable(cfg, "home", db, base)
    assert str(raised.value) == ('sink \'home\' has approval = "auto"; only sinks with '
                                 'approval = "manual" take approvals')
    with pytest.raises(ApprovalError, match=r"^unknown sink 'nope'; defined: "):
        approval_view.editable(cfg, "nope", db, base)
