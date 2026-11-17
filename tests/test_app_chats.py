"""spine_app: the page "Chats". It lists every chat of the SSOT (read-only), with the title of
its enrichment and whether the home wiki has its summary, filters by title, id or the summary's
text, marks a chat whose deletion is incomplete with the sinks that still have it, shows one chat
with its main branch folded, and saves a corrected summary by running `spine wiki edit` (waited
for, as on the approvals page)."""
import functools
import html
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

flask = pytest.importorskip("flask")

from markupsafe import escape                                   # noqa: E402

from spine.cli import main                                      # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine.wiki.chatfile import replace_body                    # noqa: E402
from spine_app import actions                                   # noqa: E402
from spine_app.actions import Runner, start_command             # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries.chats import MAX_ROWS, ChatRow, read_chat_page, read_chats  # noqa: E402
from spine_app.web import chats_routes, create_app              # noqa: E402
from tests.enrich_helpers import put_enrichment                 # noqa: E402
from tests.helpers import ingest_copy, make_event, needs_git    # noqa: E402
from tests.wiki_helpers import init_repo                        # noqa: E402

FAKE = Path(__file__).parent / "app_fake_spine.py"
FIX = Path(__file__).parent / "fixtures" / "perplexity"
TIMEOUT = 20.0
PORT = 47118
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}
ING = "2026-06-06T00:00:00+00:00"
BASE_ID = "perplexity:bfaa551494dd34aa5b7b9c4364d8f952"   # "Wie kann ich aus Perplexity …"
LORA_ID = "perplexity:f5d5ca46716c5213da2bded301e96a09"   # "How Creating a LoRA …"
BASE_TITLE = "Wie kann ich aus Perplexity meine Chats exportieren?"
LORA_TITLE = "How Creating a LoRA for Image Generating AI Works"

SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
AUTO = '\n[[sink]]\nname = "main"\nprovider = "hindsight"\nbase_url = "http://h:1"\nbank = "main"\n'
HOME = ('\n[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
        'maintain_pages = false\n')
ENRICH = '\n[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n'
SAVED = "Gespeichert. Ziele, die den Chat schon haben, bekommen den Text mit dem nächsten Lauf."


@pytest.fixture
def inst(tmp_path):
    """An instance whose spine.toml has a source and one auto sink (no manual one), and whose
    SSOT holds two chats (BASE_ID, LORA_ID)."""
    inst = open_instance(None, home=tmp_path / "inst")
    inst.config_path.write_text(SOURCE + AUTO, encoding="utf-8")
    log = EventLog(inst.home / "spine.db")
    for name in ("Wie kann ich aus Perplexity meine Chats exportiere.md",
                 "How Creating a LoRA for Image Generating AI Works.md"):
        ingest_copy(FIX / name, source="perplexity", log=log, now=ING)
    log.close()
    return inst


@pytest.fixture
def secret(inst):
    return load_or_create_secret(inst)


@pytest.fixture
def runner(inst):
    runner = Runner(inst.config_path, inst.logs_dir, command=(sys.executable, str(FAKE)))
    yield runner
    runner.shutdown()


@pytest.fixture
def app(inst, secret, runner):
    return create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)


@pytest.fixture
def client(app, secret):
    client = app.test_client()
    assert client.get(f"{BASE}/start", query_string={"key": secret}).status_code == 303
    return client


@pytest.fixture
def wiki(inst):
    """`inst` with the home wiki, the auto sink and [enrich]: BASE_ID enriched (title "T") and
    its chat file written into the home wiki (`spine sync --sink home`), LORA_ID not enriched
    (no chat file). The path of BASE_ID's home file."""
    db = inst.home / "spine.db"
    log = EventLog(db)
    try:
        put_enrichment(db, log, BASE_ID, topics=("ai/topic-layer",))
    finally:
        log.close()
    init_repo(inst.home / "wikis" / "home")
    (inst.home / "areas.txt").write_text("ai\n", encoding="utf-8")
    _config(inst, HOME, AUTO, ENRICH)
    assert main(["sync", "--sink", "home", "--config", str(inst.config_path)]) == 0
    [path] = (inst.home / "wikis" / "home" / "chats").rglob("*.md")
    return path


def _config(inst, *sinks: str) -> None:
    inst.config_path.write_text(SOURCE + "".join(sinks), encoding="utf-8")


def _get(client, path="/chats", status=200, **query) -> str:
    response = client.get(f"{BASE}{path}", query_string=query)
    assert response.status_code == status, response.status_code
    return response.get_data(as_text=True)


def _nav(page: str) -> str:
    start = page.index('<nav class="nav">')
    return page[start:page.index("</nav>", start)]


def _row(page: str, document_id: str) -> str:
    """The table row of the chat `document_id` on the chats page."""
    start = page.index(f'<tr data-id="{document_id}">')
    return page[start:page.index("</tr>", start)]


def _field(page: str) -> str:
    start = page.index(">", page.index('<textarea id="body" name="body"')) + 1
    return html.unescape(page[start:page.index("</textarea>", start)]).removeprefix("\n")


def _set_body(path: Path, body: str) -> None:
    """The home chat file at `path` with another body; its front matter (and so its content
    fingerprint) stays."""
    path.write_bytes(replace_body(path.read_bytes().decode("utf-8"), body).encode("utf-8"))


def _edit(client, document_id=BASE_ID, fingerprint="fp", body="Text.\n", headers=OWN):
    return client.post(f"{BASE}/chats/edit", headers=headers,
                       data={"id": document_id, "fingerprint": fingerprint, "body": body})


# --- the list ---------------------------------------------------------------------------------

def test_lists_every_chat_without_manual_sink(client, inst):
    # Only an auto sink, no wiki: every chat of the SSOT is listed, newest first, none with a
    # summary.
    view = read_chats(inst.config_path)
    # Both have the same last_ts (ingested without one): the document_id breaks the tie.
    assert [row.document_id for row in view.rows] == [BASE_ID, LORA_ID]
    assert view.listed == 2 and view.config_error is None and not view.db_missing
    assert all(row.has_summary is False and row.pending is None and row.source == "perplexity"
               for row in view.rows)
    page = _get(client)
    for document_id, title in ((BASE_ID, BASE_TITLE), (LORA_ID, LORA_TITLE)):
        row = _row(page, document_id)
        assert str(escape(title)) in row and "perplexity" in row
        assert "noch keine" in row
        assert f'href="/chats/chat?id={document_id}">Ansehen</a>' in row
    assert "Löschen unvollständig" not in page


def test_lists_nothing_without_a_database(client, inst):
    (inst.home / "spine.db").unlink()
    assert read_chats(inst.config_path).db_missing
    assert "Noch keine Daten eingelesen" in _get(client)


@needs_git
def test_shows_enrichment_title_and_summary_flag(client, inst, wiki):
    view = read_chats(inst.config_path)
    rows = {row.document_id: row for row in view.rows}
    assert rows[BASE_ID] == ChatRow(BASE_ID, "perplexity", BASE_TITLE, "T", rows[BASE_ID].last_ts,
                                    True, None)
    assert rows[LORA_ID].enrich_title is None and rows[LORA_ID].has_summary is False
    page = _get(client)
    base = _row(page, BASE_ID)
    assert '<span class="sub">T</span>' in base and ">ja<" in base
    lora = _row(page, LORA_ID)
    assert 'class="sub"' not in lora and "noch keine" in lora


@needs_git
def test_filter_finds_text_in_summary(client, inst, wiki):
    _set_body(wiki, "# T\n\n## Zusammenfassung\n\nDer Blutdruck war zu hoch.\n")
    view = read_chats(inst.config_path, match="blutdruck")
    assert [row.document_id for row in view.rows] == [BASE_ID] and view.listed == 1
    # Title, enrichment title and id match as well.
    assert [r.document_id for r in read_chats(inst.config_path, match="LoRA").rows] == [LORA_ID]
    assert [r.document_id for r in
            read_chats(inst.config_path, match="f5d5ca46716c").rows] == [LORA_ID]
    page = _get(client, match="Blutdruck")
    assert f'<tr data-id="{BASE_ID}">' in page and f'<tr data-id="{LORA_ID}">' not in page
    assert 'value="Blutdruck"' in page
    page = _get(client, match="nirgends")
    assert "Kein Chat passt zu diesem Filter." in page and "<tr data-id" not in page


@needs_git
def test_filter_ignores_case_and_umlauts(client, inst, wiki):
    # Review Focus 4: "ÄRZTIN" finds "Ärztin" (casefold), also when the file has it decomposed.
    _set_body(wiki, "# T\n\n## Zusammenfassung\n\nDie Ärztin riet zur Straße.\n")
    for match in ("ÄRZTIN", "ärztin", "STRASSE", "Ärztin"):
        assert [r.document_id for r in read_chats(inst.config_path, match=match).rows] \
            == [BASE_ID], match
    _set_body(wiki, "# T\n\n## Zusammenfassung\n\nDie Ärztin.\n")
    assert [r.document_id for r in read_chats(inst.config_path, match="ÄRZTIN").rows] == [BASE_ID]
    assert f'<tr data-id="{BASE_ID}">' in _get(client, match="ÄRZTIN")


@needs_git
def test_filter_finds_the_summary_of_an_older_state_of_the_chat(client, inst, wiki):
    # The chat grew since its summary was written: the file is of an older state, so there is no
    # current summary ("noch keine", nothing to correct), but its text is in the wiki and the
    # filter finds it.
    _set_body(wiki, "# T\n\n## Zusammenfassung\n\nDer Blutdruck war zu hoch.\n")
    log = EventLog(inst.home / "spine.db")
    try:
        last = log.events_for_document(BASE_ID)[-1]
        log.append([make_event(BASE_ID, "Noch eine Frage", last.id,
                               ts="2026-11-01T00:00:00+00:00")])
    finally:
        log.close()
    view = read_chats(inst.config_path, match="BLUTDRUCK")
    assert [row.document_id for row in view.rows] == [BASE_ID]
    assert view.rows[0].has_summary is False
    assert "noch keine" in _row(_get(client, match="Blutdruck"), BASE_ID)
    assert read_chat_page(inst.config_path, BASE_ID).editable is None


@needs_git
def test_an_unreadable_chat_file_is_no_match(client, inst, wiki):
    wiki.write_text("no front matter, Blutdruck\n", encoding="utf-8")
    view = read_chats(inst.config_path, match="Blutdruck")
    assert view.rows == () and view.db_error is None
    assert "Kein Chat passt zu diesem Filter." in _get(client, match="Blutdruck")
    assert {row.document_id for row in read_chats(inst.config_path).rows} == {BASE_ID, LORA_ID}


def test_at_most_200_rows(client, inst):
    log = EventLog(inst.home / "spine.db")
    try:
        log.append(make_event(f"perplexity:many-{i:03d}", f"Chat Nummer {i}",
                              ts=f"2026-10-01T00:{i // 60:02d}:{i % 60:02d}+00:00")
                   for i in range(MAX_ROWS + 1))
    finally:
        log.close()
    view = read_chats(inst.config_path)
    assert len(view.rows) == MAX_ROWS == 200 and view.listed == 203
    assert view.rows[0].document_id == f"perplexity:many-{MAX_ROWS:03d}"   # the newest first
    page = _get(client)
    assert page.count("<tr data-id=") == 200
    assert "203 Chats: Die Tabelle zeigt die neuesten 200. Der Filter grenzt sie ein." in page
    view = read_chats(inst.config_path, match="Nummer 7")      # 7 and 70 to 79
    assert view.listed == len(view.rows) == 11
    assert "Der Filter grenzt sie ein." not in _get(client, match="Nummer 7")


def test_incomplete_deletion_is_marked_with_pending_sinks(client, inst):
    db = inst.home / "spine.db"
    runs = RunLog(db)
    try:
        for details in (
                {"delete": {"chats": [{"document_id": BASE_ID, "purged": False,
                                       "sinks": {"old": "failed: x"}, "pending": ["old"]}]}},
                {"delete": {"chats": [{"document_id": BASE_ID, "purged": False,
                                       "sinks": {"main": "failed: down", "wiki": "deleted"},
                                       "pending": ["main", "team"]}]}},
                {"delete": {"document_ids": [BASE_ID], "preview": True}},     # skipped
                {"delete": {"chats": [{"document_id": "perplexity:other", "purged": True,
                                       "sinks": {}, "pending": []}]}}):
            run_id = runs.start("delete", "2026-11-17T00:00:00+00:00")
            runs.finish(run_id, "2026-11-17T00:00:01+00:00", 2, details)
        runs.finish(runs.start("sync", "2026-11-17T00:00:02+00:00"),
                    "2026-11-17T00:00:03+00:00", 0, {})
    finally:
        runs.close()
    log = EventLog(db)
    try:
        log.mark_deleted(BASE_ID, [BASE_ID], "2026-11-17T00:00:00+00:00")
        log.mark_deleted(LORA_ID, [LORA_ID], "2026-11-17T00:00:00+00:00")   # no run names it
    finally:
        log.close()
    rows = {row.document_id: row for row in read_chats(inst.config_path).rows}
    assert rows[BASE_ID].pending == ("main", "team")
    assert rows[LORA_ID].pending == ()
    page = _get(client)
    assert "Löschen unvollständig: noch in main, team" in _row(page, BASE_ID)
    lora = _row(page, LORA_ID)
    assert "Löschen unvollständig" in lora and "noch in" not in lora
    # Its page shows it marked, and offers no field: a deleted chat is not corrected.
    chat = _get(client, "/chats/chat", id=BASE_ID)
    assert "Löschen unvollständig: noch in main, team" in chat and "<textarea" not in chat
    assert read_chat_page(inst.config_path, BASE_ID).row.pending == ("main", "team")


# --- one chat ---------------------------------------------------------------------------------

def test_chat_page_shows_transcript_folded(client, inst):
    # A chat with a branch: the page shows its main branch, in order, under a fold that is
    # closed; the other branch is not shown.
    first = make_event("perplexity:branched", "Erste Frage <b>", ts="2026-11-01T00:00:00+00:00",
                       meta={"title": "Verzweigt"})
    main_answer = make_event("perplexity:branched", "Hauptantwort", first.id, role="assistant",
                             ts="2026-11-01T00:01:00+00:00")
    side_answer = make_event("perplexity:branched", "Nebenzweig-Antwort", first.id,
                             role="assistant", ts="2026-11-01T00:02:00+00:00")
    log = EventLog(inst.home / "spine.db")
    try:
        log.append([first, main_answer, side_answer])
    finally:
        log.close()
    chat_page = read_chat_page(inst.config_path, "perplexity:branched")
    assert chat_page.transcript == (("user", "Erste Frage <b>"), ("assistant", "Hauptantwort"))
    assert chat_page.row.title == "Verzweigt" and chat_page.row.source == "perplexity"
    assert chat_page.row.last_ts == "2026-11-01T00:02:00+00:00"
    assert chat_page.editable is None and chat_page.missing is None
    page = _get(client, "/chats/chat", id="perplexity:branched")
    fold = page[page.index('<details class="fold" id="transcript">'):]
    fold = fold[:fold.index("</details>")]
    assert "Erste Frage &lt;b&gt;" in fold and "Hauptantwort" in fold
    assert fold.index("Erste Frage") < fold.index("Hauptantwort")
    assert "Nebenzweig-Antwort" not in page
    assert "<h2>Verzweigt</h2>" in page
    assert "<textarea" not in page                              # no home wiki: no field


def test_an_unknown_chat_is_404(client, inst):
    page = _get(client, "/chats/chat", status=404, id="perplexity:nope")
    assert "unknown document: perplexity:nope" in page
    assert read_chat_page(inst.config_path, "perplexity:nope").row is None


@needs_git
def test_chat_page_shows_the_summary_in_a_field(client, inst, wiki):
    chat_page = read_chat_page(inst.config_path, BASE_ID)
    assert chat_page.editable is not None and "## Zusammenfassung" in chat_page.editable.body
    page = _get(client, "/chats/chat", id=BASE_ID)
    assert _field(page) == chat_page.editable.body
    assert (f'<input type="hidden" name="fingerprint" value="{chat_page.editable.fingerprint}">'
            in page)
    assert f'<input type="hidden" name="id" value="{BASE_ID}">' in page
    assert 'name="sink"' not in page and 'action="/chats/edit"' in page
    assert '<div class="sub">T</div>' in page                   # the enrichment's title
    # LORA_ID has no chat file: no field.
    assert "<textarea" not in _get(client, "/chats/chat", id=LORA_ID)
    assert read_chat_page(inst.config_path, LORA_ID).editable is None


# --- saving a corrected summary ---------------------------------------------------------------

@pytest.fixture
def fake_spine(inst, monkeypatch):
    """run_spine of the routes runs the fake CLI (tests/app_fake_spine.py) in place of `python
    -m spine`; the scenario file is fake.json next to the spine.toml."""
    monkeypatch.setattr(chats_routes, "run_spine",
                        functools.partial(actions.run_spine, command=(sys.executable, str(FAKE))))

    def scenario(*entries):
        (inst.home / "fake.json").write_text(json.dumps(list(entries)), encoding="utf-8")
    return scenario


def test_edit_saves_via_wiki_edit(client, inst, fake_spine):
    fake_spine({"echo_stdin": True}, {"echo_stdin": True, "rc": 2})
    body = "# T\r\n\r\nKorrigiert: Grüße & <Tags>.\r\n"
    response = _edit(client, fingerprint="abc", body=body)
    assert response.status_code == 303
    location = urlsplit(response.headers["Location"])
    assert location.path == "/chats/chat"
    assert parse_qs(location.query) == {"id": [BASE_ID], "saved": ["1"]}
    assert (inst.home / "fake.count").read_text() == "1"
    # The second call fails: the page shows the core's output, which names the argv and the
    # text it read (CRLF made LF), and keeps the text typed.
    response = _edit(client, fingerprint="abc", body=body)
    assert response.status_code == 422
    page = html.unescape(response.get_data(as_text=True))
    argv = ["wiki", "edit", BASE_ID, "--fingerprint", "abc", "--file", "-", "--config",
            str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in page
    assert "stdin " + json.dumps("# T\n\nKorrigiert: Grüße & <Tags>.\n", ensure_ascii=False) \
        in page
    assert "Nicht gespeichert" in page and _field(response.get_data(as_text=True)) == body
    assert '<input type="hidden" name="fingerprint" value="abc">' in response.get_data(
        as_text=True)


@pytest.mark.parametrize("document_id", ["perplexity:nope", "--all", ""])
def test_editing_an_unknown_chat_is_refused(client, inst, fake_spine, document_id):
    fake_spine({})
    response = _edit(client, document_id=document_id)
    assert response.status_code == 303
    assert response.headers["Location"] == "/chats?error=stale"
    assert not (inst.home / "fake.count").exists()
    assert "Die Chats haben sich inzwischen geändert" in _get(client, error="stale")


def test_editing_a_deleted_chat_is_refused(client, inst, fake_spine):
    fake_spine({})
    log = EventLog(inst.home / "spine.db")
    try:
        log.mark_deleted(BASE_ID, [BASE_ID], "2026-11-17T00:00:00+00:00")
    finally:
        log.close()
    response = _edit(client)
    assert response.headers["Location"] == "/chats?error=stale"
    assert not (inst.home / "fake.count").exists()


def test_editing_while_a_job_runs_is_refused(client, inst, runner, fake_spine):
    fake_spine({"wait_for": "go"}, {})
    start_command(runner, "Lauf", ("sync",))
    job = runner.current()
    end = time.monotonic() + TIMEOUT
    while "waiting" not in job.tail(100):
        assert time.monotonic() < end
        time.sleep(0.01)
    response = _edit(client, body="Mein Text.\n")
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in response.get_data(as_text=True)
    assert (inst.home / "fake.count").read_text() == "1"        # only the job's call
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_editing_needs_the_own_origin(client, inst, fake_spine):
    fake_spine({})
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert _edit(client, headers=headers).status_code == 403
    assert not (inst.home / "fake.count").exists()


@needs_git
def test_saving_writes_the_home_wiki_through_the_core(client, inst, wiki):
    # The real CLI: the home file gets the new body; the page shows it after the save.
    page = _get(client, "/chats/chat", id=BASE_ID)
    fingerprint = re.search(r'name="fingerprint" value="([0-9a-f]+)"', page)[1]
    response = _edit(client, fingerprint=fingerprint,
                     body="# T\r\n\r\n## Zusammenfassung\r\n\r\nVon Hand: Grüße.\r\n")
    assert response.status_code == 303, response.get_data(as_text=True)
    page = _get(client, "/chats/chat", id=BASE_ID, saved="1")
    assert _field(page) == "# T\n\n## Zusammenfassung\n\nVon Hand: Grüße.\n" and SAVED in page
    assert "Von Hand: Grüße." in wiki.read_text(encoding="utf-8")
    assert [r.document_id for r in read_chats(inst.config_path, match="von hand").rows] \
        == [BASE_ID]


# --- the navigation ---------------------------------------------------------------------------

def test_navigation_has_chats(client, inst):
    # Between "Freigaben" (shown only with a manual sink) and "Einstellungen".
    _config(inst, AUTO, '\n[[sink]]\nname = "team"\nprovider = "hindsight"\n'
                        'base_url = "http://h:1"\nbank = "team"\napproval = "manual"\n')
    for path in ("/", "/settings", "/approvals", "/chats"):
        nav = _nav(_get(client, path))
        assert nav.index("Freigaben") < nav.index("Chats") < nav.index("Einstellungen"), path
    assert '<a class="on" href="/chats">' in _nav(_get(client))
    assert '<a href="/chats">' in _nav(_get(client, "/"))
    _config(inst, AUTO)
    nav = _nav(_get(client, "/"))
    assert "Freigaben" not in nav and nav.index("Chats") < nav.index("Einstellungen")


def test_a_config_the_core_rejects_leads_to_the_settings(client, inst):
    inst.config_path.write_text(SOURCE + AUTO + "aproval = 1\n", encoding="utf-8")
    for path in ("/chats", "/chats/chat"):
        response = client.get(f"{BASE}{path}", query_string={"id": BASE_ID})
        assert response.status_code == 303 and response.headers["Location"] == "/settings"
