"""spine_app: the page "Chats". It lists every chat of the SSOT (read-only), with the title of
its enrichment and whether the home wiki has its summary, filters by title, id or the summary's
text, marks a chat whose deletion is incomplete with the sinks that still have it, shows one chat
with its main branch folded, and saves a corrected summary by running `spine wiki edit` (waited
for, as on the approvals page). Deleting shows the preview of `spine delete` (waited for) with the
sinks and the limits, and its button starts `spine delete … --yes` as a job: from the reachable
sinks only (`--sink`) when one cannot be built, with --ssot-only without a sink."""
import functools
import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

flask = pytest.importorskip("flask")

from spine.cli import main                                      # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.messages import Message                              # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine.wiki.chatfile import replace_body                    # noqa: E402
from spine.wiki.frontmatter import FrontMatterError             # noqa: E402
from spine.wiki.git import WikiRepoError                        # noqa: E402
from spine.wiki.versions import ChatVersion, ChatVersions       # noqa: E402
from spine_app import actions                                   # noqa: E402
from spine_app.actions import one_step                         # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.queries import chats                          # noqa: E402
from spine_app.queries.chats import MAX_ROWS, ChatRow, read_chat_page, read_chats  # noqa: E402
from spine_app.web import chats as chats_web, filters  # noqa: E402
from tests.app_html import (Node, disabled, english_page, fields, form, is_open,  # noqa: E402
                            notes, parse, posts_to)
from tests.enrich_helpers import put_enrichment                 # noqa: E402
from tests.helpers import AUTHOR_LINE, export_zip, ingest_copy, make_event, needs_git  # noqa: E402
from tests.wiki_helpers import git, init_repo, write_wiki_settings  # noqa: E402
from tests.app_helpers import (BASE, FAKE, OWN, TIMEOUT, app, body_field,  # noqa: E402,F401
                               client, in_english, runner, secret, wait_until)

FIX = Path(__file__).parent / "fixtures" / "perplexity"
ING = "2026-06-06T00:00:00+00:00"
BASE_ID = "perplexity:bfaa551494dd34aa5b7b9c4364d8f952"   # "Wie kann ich aus Perplexity …"
LORA_ID = "perplexity:f5d5ca46716c5213da2bded301e96a09"   # "How Creating a LoRA …"
BASE_TITLE = "Wie kann ich aus Perplexity meine Chats exportieren?"
LORA_TITLE = "How Creating a LoRA for Image Generating AI Works"

# A source, and the author a wiki sink needs.
SOURCE = ('db = "spine.db"\n' + AUTHOR_LINE
          + '[[sources]]\npath = "chats"\nformat = "claude-chat"\n')
AUTO = ('\n[hindsight.main]\nurl = "http://h:1"\n'
        '[sinks.main]\nprovider = "hindsight"\nhindsight = "main"\nbank = "main"\n')
HOME = ('\n[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n'
        'home = true\n')
ENRICH = '\n[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "tags.txt"\n'
SAVED = "Gespeichert. Ziele, die den Chat schon haben, bekommen den Text mit dem nächsten Lauf."
HELD = ("Gerade läuft eine andere kurze Aktion, etwa eine Sicherung oder eine Vorschau; bitte "
        "gleich noch einmal versuchen.")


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
    write_wiki_settings(init_repo(inst.home / "wikis" / "home"), pages=False)
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    _config(inst, HOME, AUTO, ENRICH)
    assert main(["sync", "--sink", "home", "--config", str(inst.config_path)]) == 0
    [path] = (inst.home / "wikis" / "home" / "chats").rglob("*.md")
    return path


def _config(inst, *sinks: str) -> None:
    inst.config_path.write_text(SOURCE + "".join(sinks), encoding="utf-8")


def _raw(client, path="/chats", status=200, **query) -> str:
    response = client.get(f"{BASE}{path}", query_string=query)
    assert response.status_code == status, response.status_code
    return response.get_data(as_text=True)


def _get(client, path="/chats", status=200, **query) -> Node:
    return parse(_raw(client, path, status, **query))


def _parsed(response) -> Node:
    return parse(response.get_data(as_text=True))


def _row(page: Node, document_id: str) -> Node:
    """The table row of the chat `document_id` on the chats page."""
    return page.one(f'[data-chat="{document_id}"]')


def _listed(page: Node) -> list[str]:
    """The ids of the chats the chats page lists, in their order."""
    return [row["data-chat"] for row in page.all("[data-chat]")]


def test_a_chat_of_claude_ai_is_from_claude(inst, client, tmp_path):
    # The export and the console fetch record their chats under one source, claude-chat; its
    # chats do not say which way they came.
    export = tmp_path / "export"
    export.mkdir()
    export_zip(export)
    assert main(["ingest", str(export), "--source", "claude-chat-export",
                 "--config", str(inst.config_path)]) == 0
    row = next(row for row in _get(client).all("[data-chat]")
               if row["data-chat"].startswith("claude-chat:"))
    assert "Claude" in [cell.text for cell in row.all("td.minor")]
    chat = _get(client, "/chats/chat", id=row["data-chat"])
    assert "Claude · " in chat.text and "Konsole (mit" not in chat.text


def _warnings(page: Node) -> list[str]:
    return [text for kind, text in notes(page) if kind == "warn"]


def _nav(page: Node) -> list[str]:
    """The labels of the navigation's links, in their order (a badge's count left out)."""
    return [link.text.split()[0] for link in page.one("nav").all("a")]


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
    assert _listed(page) == [BASE_ID, LORA_ID]
    for document_id, title in ((BASE_ID, BASE_TITLE), (LORA_ID, LORA_TITLE)):
        row = _row(page, document_id)
        assert row.text.startswith(title + " Perplexity ")     # the source by its name
        assert "noch keine" in row.text
        assert row.one("a", text="Ansehen")["href"] == f"/chats/chat?id={document_id}"
        # The title opens the chat as well: on a narrow window "Ansehen" may lie off screen.
        assert row.one("td.title a", text=title)["href"] == f"/chats/chat?id={document_id}"
    assert not page.all("[data-chat] [data-state]")         # no "Löschen unvollständig"
    assert "Löschen unvollständig" not in page.text


def test_lists_nothing_without_a_database(client, inst):
    (inst.home / "spine.db").unlink()
    assert read_chats(inst.config_path).db_missing
    assert ("info", "Noch keine Daten eingelesen „Jetzt aktualisieren“ in der Übersicht liest "
                    "die Quellen ein; danach stehen die Chats hier.") in notes(_get(client))


@needs_git
def test_shows_enrichment_title_and_summary_flag(client, inst, wiki):
    view = read_chats(inst.config_path)
    rows = {row.document_id: row for row in view.rows}
    assert rows[BASE_ID] == ChatRow(BASE_ID, "perplexity", BASE_TITLE, "T", rows[BASE_ID].last_ts,
                                    True, None)
    assert rows[LORA_ID].enrich_title is None and rows[LORA_ID].has_summary is False
    page = _get(client)
    base = _row(page, BASE_ID)
    assert base.one("[data-sub]").text == "T"
    assert "ja" in base.text.split() and "noch keine" not in base.text
    lora = _row(page, LORA_ID)
    assert not lora.all("[data-sub]") and "noch keine" in lora.text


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
    assert _listed(page) == [BASE_ID]
    assert fields(form(page, "/chats")) == {"match": "Blutdruck"}     # the filter keeps it
    page = _get(client, match="nirgends")
    assert page.one("[data-card=chats]").text == "Kein Chat passt zu diesem Filter."
    assert _listed(page) == []


@needs_git
def test_filter_ignores_case_and_umlauts(client, inst, wiki):
    # "ÄRZTIN" finds "Ärztin" (casefold), also when the file has it decomposed.
    _set_body(wiki, "# T\n\n## Zusammenfassung\n\nDie Ärztin riet zur Straße.\n")
    for match in ("ÄRZTIN", "ärztin", "STRASSE", "Ärztin"):
        assert [r.document_id for r in read_chats(inst.config_path, match=match).rows] \
            == [BASE_ID], match
    _set_body(wiki, "# T\n\n## Zusammenfassung\n\nDie Ärztin.\n")
    assert [r.document_id for r in read_chats(inst.config_path, match="ÄRZTIN").rows] == [BASE_ID]
    assert _listed(_get(client, match="ÄRZTIN")) == [BASE_ID]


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
    assert "noch keine" in _row(_get(client, match="Blutdruck"), BASE_ID).text
    assert read_chat_page(inst.config_path, BASE_ID).editable is None


@needs_git
def test_an_unreadable_chat_file_is_no_match(client, inst, wiki):
    wiki.write_text("no front matter, Blutdruck\n", encoding="utf-8")
    view = read_chats(inst.config_path, match="Blutdruck")
    assert view.rows == () and view.db_error is None
    assert _get(client, match="Blutdruck").one("[data-card=chats]").text \
        == "Kein Chat passt zu diesem Filter."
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
    assert len(page.all("[data-chat]")) == 200
    assert notes(page.one("[data-card=chats]")) == [
        ("info", "203 Chats: Die Tabelle zeigt die neuesten 200. Der Filter grenzt sie ein.")]
    view = read_chats(inst.config_path, match="Nummer 7")      # 7 and 70 to 79
    assert view.listed == len(view.rows) == 11
    page = _get(client, match="Nummer 7")
    assert len(page.all("[data-chat]")) == 11 and notes(page.one("[data-card=chats]")) == []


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
    assert _row(page, BASE_ID).one("[data-state]").text \
        == "Löschen unvollständig: noch in main, team"
    assert _row(page, LORA_ID).one("[data-state]").text == "Löschen unvollständig"
    # Its page shows it marked, and offers no field: a deleted chat is not corrected.
    chat = _get(client, "/chats/chat", id=BASE_ID)
    assert _warnings(chat) == ["Löschen unvollständig: noch in main, team Der Chat steht auf der "
                               "Löschliste; kein Lauf liest ihn mehr ein oder überträgt ihn."]
    assert not chat.all("textarea")
    assert read_chat_page(inst.config_path, BASE_ID).row.pending == ("main", "team")



def test_delete_runs_of_an_unexpected_shape_do_not_break_the_list(client, inst):
    # The run log is the SSOT's and may hold rows written by hand or by an older core: a value
    # of an unexpected type counts as absent, never as a page that fails.
    db = inst.home / "spine.db"
    runs = RunLog(db)
    try:
        for details in (
                {"delete": {"chats": [{"document_id": BASE_ID, "pending": ["old"]}]}},
                [1, 2],
                {"delete": "x"},
                {"delete": {"chats": "x"}},
                {"delete": {"chats": [1, None, {"document_id": 7, "pending": ["x"]},
                                      {"document_id": LORA_ID, "pending": ["a", 2, None]},
                                      {"document_id": "perplexity:other", "pending": "main"}]}}):
            run_id = runs.start("delete", "2026-11-17T00:00:00+00:00")
            runs.finish(run_id, "2026-11-17T00:00:01+00:00", 2, details)
    finally:
        runs.close()
    log = EventLog(db)
    try:
        log.mark_deleted(BASE_ID, [BASE_ID], "2026-11-17T00:00:00+00:00")
        log.mark_deleted(LORA_ID, [LORA_ID], "2026-11-17T00:00:00+00:00")
    finally:
        log.close()
    rows = {row.document_id: row for row in read_chats(inst.config_path).rows}
    assert rows[BASE_ID].pending == ("old",)
    assert rows[LORA_ID].pending == ("a",)
    page = _get(client)
    assert _row(page, BASE_ID).one("[data-state]").text == "Löschen unvollständig: noch in old"
    assert read_chat_page(inst.config_path, LORA_ID).row.pending == ("a",)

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
    raw = _raw(client, "/chats/chat", id="perplexity:branched")
    page = parse(raw)
    fold = page.one("[data-card=transcript] details#transcript")
    assert not is_open(fold)
    assert [turn.raw_text for turn in fold.all("pre")] == ["Nutzer: Erste Frage <b>",
                                                          "Assistent: Hauptantwort"]
    assert "Erste Frage &lt;b&gt;" in raw                      # the chat's text is escaped
    assert "Nebenzweig-Antwort" not in raw
    assert page.one("h2").text == "Verzweigt"
    assert page.one('[data-chat="perplexity:branched"] [data-state]').text \
        == "Noch keine Zusammenfassung im Home-Wiki"
    assert not page.all("textarea")                             # no home wiki: no field


def test_an_unknown_chat_is_404(client, inst):
    page = _get(client, "/chats/chat", status=404, id="perplexity:nope")
    assert _warnings(page) == ["Diesen Chat gibt es nicht Unbekannter Chat: perplexity:nope"]
    assert read_chat_page(inst.config_path, "perplexity:nope").row is None
    page = english_page(in_english(client).get(f"{BASE}/chats/chat",
                                               query_string={"id": "perplexity:nope"}), 404)
    assert _warnings(page)[0].endswith(" unknown document: perplexity:nope")


@needs_git
def test_chat_page_shows_the_summary_in_a_field(client, inst, wiki):
    chat_page = read_chat_page(inst.config_path, BASE_ID)
    assert chat_page.editable is not None and "## Zusammenfassung" in chat_page.editable.body
    page = _get(client, "/chats/chat", id=BASE_ID)
    summary = page.one("[data-card=summary]")
    assert body_field(summary) == chat_page.editable.body
    assert fields(form(summary, "/chats/edit")) == {
        "id": BASE_ID, "fingerprint": chat_page.editable.fingerprint,
        "body": chat_page.editable.body}
    assert not page.all("[name=sink]")
    assert page.one("[data-sub]").text == "T"                   # the enrichment's title
    assert page.one(f'[data-chat="{BASE_ID}"] [data-state]').text \
        == "Zusammenfassung im Home-Wiki"
    # LORA_ID has no chat file: no field.
    assert not _get(client, "/chats/chat", id=LORA_ID).all("textarea")
    assert read_chat_page(inst.config_path, LORA_ID).editable is None


def _commit_body(wiki: Path, body: str, message: str) -> None:
    """The home chat file at `wiki` with the body `body`, committed with `message`."""
    _set_body(wiki, body)
    git(wiki.parent, "commit", "-q", "-am", message)


@needs_git
def test_chat_page_lists_earlier_versions(client, inst, wiki):
    # The run's body, then a correction by hand, then the body as it is now (not committed):
    # the two earlier ones, newest first; the current one is not listed.
    first = read_chat_page(inst.config_path, BASE_ID).editable.body
    path = wiki.relative_to(inst.home / "wikis" / "home").as_posix()
    _commit_body(wiki, "# T\n\nVon Hand.\n", f"spine: edit {path}")
    _set_body(wiki, "# T\n\nJetzt.\n")
    chat_page = read_chat_page(inst.config_path, BASE_ID)
    assert chat_page.editable.body == "# T\n\nJetzt.\n"
    assert chat_page.versions_error is None
    assert [(v.kind, v.body) for v in chat_page.versions.versions] \
        == [("edit", "# T\n\nVon Hand.\n"), ("run", first)]
    assert chat_page.versions.more is False
    limited = read_chat_page(inst.config_path, BASE_ID, versions_limit=1).versions
    assert [v.body for v in limited.versions] == ["# T\n\nVon Hand.\n"]
    assert limited.more is True
    # Without a summary to correct, no versions either.
    lora = read_chat_page(inst.config_path, LORA_ID)
    assert (lora.editable, lora.versions, lora.versions_error) == (None, None, None)


@needs_git
def test_the_page_reads_as_many_versions_as_app_says(client, inst, wiki, monkeypatch):
    asked = []

    def spy(*args, **kwargs):
        asked.append(kwargs.get("versions_limit"))
        return read_chat_page(*args, **kwargs)
    monkeypatch.setattr(chats_web, "read_chat_page", spy)
    _get(client, "/chats/chat", id=BASE_ID)
    with inst.config_path.open("a", encoding="utf-8") as config:
        config.write("\n[app]\nsummary_versions = 3\n")
    _get(client, "/chats/chat", id=BASE_ID)
    assert asked == [10, 3]


@needs_git
@pytest.mark.parametrize("raised, error", [
    (WikiRepoError("git log failed: no commits"), "git log failed: no commits"),
    (OSError("disk gone"), "the home wiki's chat file cannot be read (disk gone)"),
    (FrontMatterError("no front matter"),
     "the home wiki's chat file cannot be read (no front matter)")])
def test_versions_error_keeps_the_field(client, inst, wiki, monkeypatch, raised, error):
    # A home wiki whose git fails (or a chat file that cannot be read a second time, changed
    # in between): the summary to correct stays, the versions give way to why, no 500.
    def fail(*args):
        raise raised
    target = "chat_versions" if isinstance(raised, WikiRepoError) else "find_chat_file"
    monkeypatch.setattr(chats, target, fail)
    chat_page = read_chat_page(inst.config_path, BASE_ID)
    assert chat_page.editable is not None
    assert (chat_page.versions, chat_page.versions_error) == (None, error)
    page = _get(client, "/chats/chat", id=BASE_ID)
    assert body_field(page) == chat_page.editable.body


# --- earlier versions of a summary ------------------------------------------------------------

GIT_HINT = ("Ältere Fassungen stehen in der Git-Historie des Home-Wikis; wie viele hier stehen, "
            "sagt [app] summary_versions in der spine.toml.")


def _versions(page: Node) -> list[Node]:
    """The folds of the earlier versions on a chat's page, newest first."""
    return page.all("details#versions details")


def _earlier(inst, wiki) -> list:
    """BASE_ID's summary corrected by hand and committed, then changed again: its two earlier
    versions (ChatVersion), newest first."""
    path = wiki.relative_to(inst.home / "wikis" / "home").as_posix()
    _commit_body(wiki, "# T\n\nVon Hand.\n", f"spine: edit {path}")
    _set_body(wiki, "# T\n\nJetzt.\n")
    return list(read_chat_page(inst.config_path, BASE_ID).versions.versions)


@needs_git
def test_versions_fold_beside_the_field(client, inst, wiki):
    # A chat file as committed has no earlier version: no section.
    assert _get(client, "/chats/chat", id=BASE_ID).first("details#versions") is None
    earlier = _earlier(inst, wiki)
    page = _get(client, "/chats/chat", id=BASE_ID)
    edit_form = form(page, "/chats/edit")
    outer = edit_form.one("details#versions")
    assert not is_open(outer)
    assert edit_form.one("details#versions > summary").text == "Frühere Fassungen (2)"
    folds = _versions(page)
    assert [(fold.one("summary").text, fold.one("pre").raw_text) for fold in folds] == [
        (f"{filters.local_time(earlier[0].when, 'de')} · Korrektur von Hand",
         "# T\n\nVon Hand.\n"),
        (f"{filters.local_time(earlier[1].when, 'de')} · von einem Lauf geschrieben",
         earlier[1].body)]
    for fold, version in zip(folds, earlier):
        assert not is_open(fold)
        take = fold.one("button[name=version]")
        assert (take["value"], take["formaction"], take.text) \
            == (version.commit, "/chats/take", "Ins Feld übernehmen")
        assert posts_to(take) == "/chats/edit"          # it sends the form, the field with it
    assert GIT_HINT not in outer.text
    # The field stays as it is: the versions are beside it, not in it.
    assert body_field(page) == "# T\n\nJetzt.\n"
    # More earlier versions than [app] summary_versions: the newest ones, then where the rest is.
    with inst.config_path.open("a", encoding="utf-8") as config:
        config.write("\n[app]\nsummary_versions = 1\n")
    page = _get(client, "/chats/chat", id=BASE_ID)
    outer = page.one("details#versions")
    assert page.one("details#versions > summary").text == "Frühere Fassung (1)"
    assert GIT_HINT in outer.text
    # A chat without a summary to correct has none either.
    assert _get(client, "/chats/chat", id=LORA_ID).first("details#versions") is None


@needs_git
def test_versions_say_their_kind(client, inst, wiki, monkeypatch):
    kinds = {"edit": "Korrektur von Hand",
             "keep": "vor dem Neuschreiben durch einen Lauf gesichert",
             "restore": "aus einer Sicherung wiederhergestellt",
             "run": "von einem Lauf geschrieben"}
    assert set(kinds) == set(chats_web.VERSION_KINDS)
    versions = ChatVersions(tuple(ChatVersion(f"c{i}", "2026-11-14T09:41:00+00:00", kind, "B\n")
                                  for i, kind in enumerate(kinds)), more=False)
    monkeypatch.setattr(chats, "chat_versions", lambda *args: versions)
    folds = _versions(_get(client, "/chats/chat", id=BASE_ID))
    assert [fold.one("summary").text.split(" · ")[1] for fold in folds] == list(kinds.values())


@needs_git
@pytest.mark.parametrize("raised, error", [
    (WikiRepoError("git log failed: no commits"), "git log failed: no commits"),
    (OSError("disk gone"), "Die Chatdatei des Home-Wikis lässt sich nicht lesen (disk gone)")])
def test_versions_error_is_a_note(client, inst, wiki, monkeypatch, raised, error):
    # Why the versions cannot be read, in the page's language, beside the field; no fold.
    def fail(*args):
        raise raised
    target = "chat_versions" if isinstance(raised, WikiRepoError) else "find_chat_file"
    monkeypatch.setattr(chats, target, fail)
    summary = _get(client, "/chats/chat", id=BASE_ID).one("[data-card=summary]")
    assert _warnings(summary) == [f"Frühere Fassungen lassen sich nicht lesen {error}"]
    assert summary.first("details#versions") is None
    assert summary.first("button[name=version]") is None


# --- saving a corrected summary ---------------------------------------------------------------

@pytest.fixture
def fake_spine(inst, monkeypatch):
    """run_spine of the routes runs the fake CLI (tests/app_fake_spine.py) in place of `python
    -m spine`; the scenario file is fake.json next to the spine.toml."""
    fake = functools.partial(actions.run_spine, command=(sys.executable, str(FAKE)))
    monkeypatch.setattr(chats_web, "run_spine", fake)   # deleting's preview, saving a summary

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
    summary = _parsed(response).one("[data-card=summary]")
    [refusal] = _warnings(summary)
    argv = ["wiki", "edit", BASE_ID, "--fingerprint", "abc", "--file", "-", "--config",
            str(inst.config_path.resolve())]
    assert refusal.startswith("Nicht gespeichert ")
    assert "argv " + json.dumps(argv) in refusal
    assert "stdin " + json.dumps("# T\n\nKorrigiert: Grüße & <Tags>.\n", ensure_ascii=False) \
        in refusal
    assert fields(form(summary, "/chats/edit")) == {"id": BASE_ID, "fingerprint": "abc",
                                                    "body": body}


@pytest.mark.parametrize("document_id", ["perplexity:nope", "--all", ""])
def test_editing_an_unknown_chat_is_refused(client, inst, fake_spine, document_id):
    fake_spine({})
    response = _edit(client, document_id=document_id)
    assert response.status_code == 303
    assert response.headers["Location"] == "/chats?error=stale"
    assert not (inst.home / "fake.count").exists()
    [warning] = _warnings(_get(client, error="stale"))
    assert warning.startswith("Die Chats haben sich inzwischen geändert")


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


def test_editing_and_deleting_refused_while_another_action_holds_the_runner(client, inst,
                                                                            runner, fake_spine):
    """Another tab's short action (a backup, a preview, a save) holds the runner: no save and
    no preview of a deletion runs beside it, and no job starts."""
    fake_spine({}, {})
    with runner.hold("backup"):
        response = _edit(client, body="Mein Text.\n")
        assert response.status_code == 422
        assert _warnings(_parsed(response).one("[data-card=summary]")) \
            == ["Nicht gespeichert " + HELD]
        response = _delete(client, [BASE_ID])
        assert response.headers["Location"] == "/chats?error=held"
        response = _confirm(client, [BASE_ID], reach=["main"])
        assert response.headers["Location"] == "/chats?error=held"
    assert not (inst.home / "fake.count").exists()             # the core was not called
    assert runner.current() is None
    assert _warnings(_get(client, error="held")) == [HELD]


def _update_meanwhile(client, monkeypatch, module) -> list:
    """Make `module`'s run_spine press "Jetzt aktualisieren" (POST /update, as from another tab)
    before it runs the core: the responses of those presses, in a list."""
    real, pressed = module.run_spine, []

    def run_spine(*args, **kwargs):
        pressed.append(client.post(f"{BASE}/update", headers=OWN))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "run_spine", run_spine)
    return pressed


def test_a_job_started_while_a_summary_is_saved_is_refused(client, inst, runner, fake_spine,
                                                           monkeypatch):
    """Saving holds the runner (Runner.hold) from its check to the core's end: a job started
    meanwhile (from another tab) is refused, and none runs beside it."""
    fake_spine({})
    pressed = _update_meanwhile(client, monkeypatch, chats_web)
    assert _edit(client, body="Mein Text.\n").status_code == 303
    [response] = pressed
    assert response.headers["Location"] == "/?error=held"
    assert runner.current() is None


def test_a_job_started_while_the_delete_preview_is_made_is_refused(client, inst, runner,
                                                                   fake_spine, monkeypatch):
    """The preview of a deletion holds the runner while the core makes it: a job started
    meanwhile is refused."""
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", *ASKED]})
    pressed = _update_meanwhile(client, monkeypatch, chats_web)
    assert _delete(client, [BASE_ID]).status_code == 200
    [response] = pressed
    assert response.headers["Location"] == "/?error=held"
    assert runner.current() is None


def test_editing_while_a_job_runs_is_refused(client, inst, runner, fake_spine):
    fake_spine({"wait_for": "go"}, {})
    runner.start("Lauf", one_step(("sync",)))
    job = runner.current()
    end = time.monotonic() + TIMEOUT
    while "waiting" not in job.tail(100):
        assert time.monotonic() < end
        time.sleep(0.01)
    response = _edit(client, body="Mein Text.\n")
    assert response.status_code == 422
    page = _parsed(response)
    assert _warnings(page.one("[data-card=summary]")) \
        == ["Nicht gespeichert Es läuft schon ein Lauf."]
    assert page.one("[data-card=summary] [data-note=warn]")["role"] == "alert"
    # The text kept is not saved: when the job ends, the page keeps it (app.js) instead of
    # loading the chat anew; the panel of the page returns to the chat.
    assert page.one("textarea#body").has("data-unsaved")
    assert page.one("#run")["hx-get"] == f"/run?back=chat&id={BASE_ID}"
    assert (inst.home / "fake.count").read_text() == "1"        # only the job's call
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_a_save_above_the_upload_limit_is_refused_not_failed(app, client, inst, fake_spine):
    # The app's answer to a body above MAX_CONTENT_LENGTH reads nothing of the body again.
    fake_spine({})
    app.config["MAX_CONTENT_LENGTH"] = 100
    response = _edit(client, body="x" * 1000)
    assert response.status_code == 413
    assert "Die Datei ist zu groß" in _parsed(response).text
    assert not (inst.home / "fake.count").exists()


def test_editing_needs_the_own_origin(client, inst, fake_spine):
    fake_spine({})
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert _edit(client, headers=headers).status_code == 403
    assert not (inst.home / "fake.count").exists()


@needs_git
def test_saving_writes_the_home_wiki_through_the_core(client, inst, wiki):
    # The real CLI: the home file gets the new body; the page shows it after the save.
    page = _get(client, "/chats/chat", id=BASE_ID)
    fingerprint = fields(form(page, "/chats/edit"))["fingerprint"]
    assert not page.one("textarea#body").has("data-unsaved")      # the text as saved
    response = _edit(client, fingerprint=fingerprint,
                     body="# T\r\n\r\n## Zusammenfassung\r\n\r\nVon Hand: Grüße.\r\n")
    assert response.status_code == 303, response.get_data(as_text=True)
    page = _get(client, "/chats/chat", id=BASE_ID, saved="1")
    assert body_field(page) == "# T\n\n## Zusammenfassung\n\nVon Hand: Grüße.\n"
    assert notes(page.one("[data-card=summary]")) == [("ok", SAVED)]
    assert "Von Hand: Grüße." in wiki.read_text(encoding="utf-8")
    assert [r.document_id for r in read_chats(inst.config_path, match="von hand").rows] \
        == [BASE_ID]


def _take(client, version, fingerprint="fp0", body="getippt\n", headers=OWN):
    return client.post(f"{BASE}/chats/take", headers=headers,
                       data={"id": BASE_ID, "fingerprint": fingerprint, "body": body,
                             "version": version})


@needs_git
def test_take_puts_the_version_into_the_field(client, inst, wiki, fake_spine):
    fake_spine({"echo_stdin": True, "rc": 2})
    version = _earlier(inst, wiki)[0]
    response = _take(client, version.commit)
    assert response.status_code == 200
    page = _parsed(response)
    summary = page.one("[data-card=summary]")
    # The version's body in the field, not saved yet (data-unsaved), with the fingerprint the
    # form was written against; the note says what happened and what "Save" does.
    assert fields(form(summary, "/chats/edit")) \
        == {"id": BASE_ID, "fingerprint": "fp0", "body": "# T\n\nVon Hand.\n"}
    assert page.one("textarea#body").has("data-unsaved")
    assert notes(summary) == [("info", (
        f"Im Feld steht jetzt die Fassung vom {filters.local_time(version.when, 'de')}; sie "
        "ersetzt den Text, der vorher darin stand. Erst „Speichern“ macht sie zur aktuellen "
        "Zusammenfassung."))]
    assert len(_versions(page)) == 2                   # the versions stay to compare
    assert not (inst.home / "fake.count").exists()      # taking runs no core
    assert wiki.read_text(encoding="utf-8").endswith("Jetzt.\n")    # nor writes the wiki
    # Saving then goes through `spine wiki edit` with that fingerprint.
    sent = fields(form(summary, "/chats/edit"))
    response = _edit(client, sent["id"], sent["fingerprint"], sent["body"])
    [refusal] = _warnings(_parsed(response).one("[data-card=summary]"))
    argv = ["wiki", "edit", BASE_ID, "--fingerprint", "fp0", "--file", "-", "--config",
            str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in refusal
    assert "stdin " + json.dumps("# T\n\nVon Hand.\n") in refusal


@needs_git
def test_a_version_with_markup_shows_as_text(client, inst, wiki, fake_spine):
    # A version's body is text: shown as written in its <pre> and, once taken, in the field;
    # a `</textarea>` in it ends nothing, a `<script>` in it runs nothing.
    fake_spine({})
    body = "# T\n\nA </textarea><script>alert(1)</script> & </pre> <b>x</b>\n"
    path = wiki.relative_to(inst.home / "wikis" / "home").as_posix()
    _commit_body(wiki, body, f"spine: edit {path}")
    _set_body(wiki, "# T\n\nJetzt.\n")
    version = read_chat_page(inst.config_path, BASE_ID).versions.versions[0]
    raw = _raw(client, "/chats/chat", id=BASE_ID)
    assert "<script>" not in raw and "</textarea><script>" not in raw
    assert _versions(parse(raw))[0].one("pre").raw_text == body
    assert body_field(parse(raw)) == "# T\n\nJetzt.\n"
    response = _take(client, version.commit)
    assert response.status_code == 200
    raw = response.get_data(as_text=True)
    assert "<script>" not in raw
    assert body_field(parse(raw)) == body


@needs_git
def test_take_of_an_unknown_version_keeps_the_typed_text(client, inst, wiki, fake_spine):
    fake_spine({})
    _earlier(inst, wiki)
    response = _take(client, "deadbeef")
    assert response.status_code == 422
    summary = _parsed(response).one("[data-card=summary]")
    assert fields(form(summary, "/chats/edit")) \
        == {"id": BASE_ID, "fingerprint": "fp0", "body": "getippt\n"}
    assert _warnings(summary) == [
        "Nicht gespeichert Diese Fassung steht nicht mehr unter den früheren Fassungen (die "
        "Zusammenfassung hat sich inzwischen geändert); das Feld behält seinen Text."]
    assert _take(client, "deadbeef", headers={}).status_code == 403
    assert not (inst.home / "fake.count").exists()


@needs_git
def test_take_works_while_a_job_runs(client, inst, wiki, runner, fake_spine):
    # Taking only reads: it is not locked by a job, unlike saving.
    fake_spine({"wait_for": "go"})
    version = _earlier(inst, wiki)[0]
    runner.start("Lauf", one_step(("sync",)))
    job = runner.current()
    end = time.monotonic() + TIMEOUT
    while "waiting" not in job.tail(100):
        assert time.monotonic() < end
        time.sleep(0.01)
    page = _get(client, "/chats/chat", id=BASE_ID)
    assert not disabled(page.one(f"button[value={version.commit}]"))
    assert disabled(page.one("[data-card=summary] button", text="Speichern"))
    response = _take(client, version.commit)
    assert response.status_code == 200
    assert body_field(_parsed(response)) == version.body
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


# --- the navigation ---------------------------------------------------------------------------

def test_navigation_has_chats(client, inst):
    # Between "Freigaben" (shown only with a manual sink) and "Einstellungen".
    _config(inst, AUTO, '\n[hindsight.team]\nurl = "http://h:1"\n[sinks.team]\n'
                        'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
                        'approval = "manual"\n')
    for path in ("/", "/settings/sources", "/approvals", "/chats"):
        assert _nav(_get(client, path)) == ["Übersicht", "Freigaben", "Chats", "Einstellungen"], \
            path
    current = _get(client).one("nav a[aria-current=page]")
    assert current.text == "Chats" and current["href"] == "/chats"
    chats_link = _get(client, "/").one("nav").one("a", text="Chats")
    assert chats_link["href"] == "/chats" and not chats_link.has("aria-current")
    _config(inst, AUTO)
    assert _nav(_get(client, "/")) == ["Übersicht", "Chats", "Einstellungen"]


def test_a_config_the_core_rejects_leads_to_the_settings(client, inst):
    inst.config_path.write_text(SOURCE + AUTO + "aproval = 1\n", encoding="utf-8")
    for path in ("/chats", "/chats/chat"):
        response = client.get(f"{BASE}{path}", query_string={"id": BASE_ID})
        assert response.status_code == 303 and response.headers["Location"] == "/settings"


# --- deleting ---------------------------------------------------------------------------------

KEYED = ('\n[hindsight.keyed]\nurl = "http://h:1"\n'
         'token_file = "no-such-key"\n[sinks.keyed]\n'
         'provider = "hindsight"\nhindsight = "keyed"\nbank = "keyed"\n')
ASK = "re-run with --yes to delete"
# The core's last lines of a preview of deleting: the code of its question, then the question.
ASKED = [Message("delete.ask", {}).json_line(), ASK]
LIMITS = ("Im Git bleibt der Text in der Historie des Home-Wikis und jedes Forge-Wikis.",
          "Ein Radar-Ziel kann nicht löschen; eine übertragene Kopie bleibt.",
          "Ältere Sicherungen, Exporte und spine.db.before-restore enthalten den Chat "
          "weiter.",
          "Die Quelldateien und das Archiv von „Rohdaten archivieren“ ([archive]) bleiben, wo sie "
          "sind (der Chat wird aber nie wieder eingelesen).")


def _delete(client, ids, path="/chats/delete", **form):
    return client.post(f"{BASE}{path}", headers=OWN, data={"id": ids, **form})


def _confirm(client, ids, reach=()):
    return _delete(client, ids, "/chats/delete/confirm", reach=list(reach))


def _preview(page: Node) -> str:
    """The core's preview of the deletion, as the delete page shows it."""
    return page.one("[data-card=preview] pre").raw_text


def _targets(page: Node) -> dict[str, str]:
    """The delete page's sinks, by name, with what the page says of each (their order kept)."""
    return {row["data-sink"]: row.text
            for row in page.one("[data-card=targets]").all("[data-sink]")}


def _confirm_form(page: Node) -> Node:
    return form(page, "/chats/delete/confirm")


def _started(runner) -> tuple[str, ...]:
    """The argv of the runner's job, once it ended."""
    job = runner.current()
    assert job is not None and job.title == "Löschen"
    assert job.wait(TIMEOUT)
    [step] = job.steps
    return step.argv


def test_delete_shows_preview_and_limits(client, inst, runner, fake_spine):
    fake_spine({"rc": 2, "lines": [f"document: {LORA_ID}", f"title: {LORA_TITLE}", "events: 4",
                                   "branches: 1", f"document: {BASE_ID}", "events: 2",
                                   "branches: 1", "sinks: main", *ASKED]},
               {"rc": 0, "lines": ["delete: something odd"]})
    response = _delete(client, [LORA_ID, BASE_ID, LORA_ID])
    assert response.status_code == 200
    page = _parsed(response)
    preview = _preview(page)
    argv = ["delete", LORA_ID, BASE_ID, "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in preview               # each id once, in the order given
    for line in (f"document: {LORA_ID}", f"title: {LORA_TITLE}", "events: 4", "sinks: main"):
        assert line in preview.splitlines()
    assert ASK not in page.text and "spine-message" not in page.text
    assert "Was bleibt " + " ".join(LIMITS) in _warnings(page)
    # The target, and the button that deletes everywhere, with the ids and the reachable sinks.
    assert _targets(page) == {"main": "main löscht den Chat"}
    confirm = _confirm_form(page)
    assert confirm.one("button").text == "Endgültig löschen"
    assert "erreichbaren Zielen" not in page.text
    assert fields(confirm) == {"id": [LORA_ID, BASE_ID], "reach": "main"}
    assert page.one("a", text="Abbrechen")["href"] == "/chats"
    assert runner.current() is None                            # the preview starts no job
    # A preview the core did not end with its question: its output, no button.
    response = _delete(client, [BASE_ID])
    assert response.status_code == 422
    page = _parsed(response)
    [failed] = _warnings(page)
    assert "delete: something odd" in failed
    assert not page.all('form[action="/chats/delete/confirm"]')
    assert "Endgültig löschen" not in page.text
    assert runner.current() is None


def test_a_last_line_like_the_question_without_its_code_is_no_preview(client, inst, runner,
                                                                       fake_spine):
    """The preview is known by the code of the core's question, not by the text of the last
    line: an output that ends with that text but has no code is shown as a failure."""
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", "sinks: main", ASK]})
    response = _delete(client, [BASE_ID])
    assert response.status_code == 422
    page = _parsed(response)
    [failed] = _warnings(page)
    assert failed.endswith("sinks: main " + ASK)
    assert not page.all('form[action="/chats/delete/confirm"]')
    assert runner.current() is None


def test_a_line_after_the_coded_question_is_no_preview(client, inst, runner, fake_spine):
    """A line after the question (a database error at the end of the run, say) makes the output
    no preview, although it holds the question's code: its output, no button."""
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", "sinks: main", *ASKED,
                                   "cannot use the database d.db: database is locked"]})
    response = _delete(client, [BASE_ID])
    assert response.status_code == 422
    page = _parsed(response)
    [failed] = _warnings(page)
    assert failed.endswith(ASK + " cannot use the database d.db: database is locked")
    assert not page.all('form[action="/chats/delete/confirm"]')
    assert runner.current() is None


def test_confirm_starts_delete_yes_with_every_id(client, inst, runner):
    response = _confirm(client, [LORA_ID, BASE_ID, LORA_ID], reach=["main"])
    assert response.status_code == 303 and response.headers["Location"] == "/chats"
    assert _started(runner) == ("delete", LORA_ID, BASE_ID, "--yes")
    # The chats page shows the job's panel and returns to itself.
    page = _get(client)
    assert page.one("#run").one("h3").text == "Löschen"
    response = client.get(f"{BASE}/run", query_string={"back": "chats"})
    assert response.headers["HX-Redirect"] == "/chats"


def test_unreachable_sink_offers_partial_delete_with_sink_flags(client, inst, runner,
                                                                 fake_spine):
    _config(inst, AUTO, KEYED)
    targets = {t.name: t for t in chats.delete_targets(inst.config_path)}
    assert targets["main"] == chats.DeleteTarget("main", True, None)
    keyed = targets["keyed"]
    assert keyed.can_delete and "no-such-key" in keyed.error
    assert not keyed.error.startswith("sink ")
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", "events: 2", "branches: 1",
                                   "sinks: main, keyed (cannot be reached: x)", *ASKED]})
    page = _parsed(_delete(client, [BASE_ID]))
    confirm = _confirm_form(page)
    assert confirm.one("button").text == "Aus den erreichbaren Zielen löschen"
    assert "Endgültig löschen" not in page.text
    assert _targets(page)["keyed"] == " ".join(
        f"keyed nicht erreichbar: {keyed.error} · wird ausgelassen, der Chat bleibt dort".split())
    assert fields(confirm) == {"id": BASE_ID, "reach": "main"}  # the reachable sink only
    # A confirmation from a page on which every sink was reachable starts nothing.
    response = _confirm(client, [BASE_ID], reach=["main", "keyed"])
    assert response.headers["Location"] == "/chats?error=stale" and runner.current() is None
    response = _confirm(client, [BASE_ID], reach=["main"])
    assert response.status_code == 303 and response.headers["Location"] == "/chats"
    assert _started(runner) == ("delete", BASE_ID, "--yes", "--sink", "main")


def test_an_unreachable_radar_does_not_make_the_deletion_incomplete(client, inst, runner,
                                                                    fake_spine):
    """A sink that cannot delete (a radar) keeps its copy whether it is reached or not, and the
    core purges the chat all the same: no "Löschen unvollständig" for it, no "der Chat bleibt
    dort"."""
    radar = ('\n[sinks.radar]\nprovider = "radar"\nbase_url = "http://x"\n'
             'bank = "r"\napi_key_file = "no-such-key"\n')
    _config(inst, AUTO, radar)
    (_, target) = chats.delete_targets(inst.config_path)
    assert target.name == "radar" and not target.can_delete and target.error
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", "events: 2", "branches: 1",
                                   "sinks: main, radar (cannot be reached: x)", *ASKED]})
    page = _parsed(_delete(client, [BASE_ID]))
    assert _targets(page)["radar"] == " ".join(
        f"radar nicht erreichbar: {target.error} · kann ohnehin nicht löschen; eine übertragene "
        f"Kopie bleibt".split())
    assert "der Chat bleibt dort" not in page.text and "Löschen unvollständig" not in page.text
    assert _confirm_form(page).one("button").text == "Aus den erreichbaren Zielen löschen"
    # An unreachable sink that could delete: the deletion stays incomplete, the note says so.
    _config(inst, AUTO, radar, KEYED)
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", "sinks: main, radar, keyed",
                                   *ASKED]})
    page = _parsed(_delete(client, [BASE_ID]))
    assert [name for name, text in _targets(page).items()
            if "der Chat bleibt dort" in text] == ["keyed"]
    assert page.text.count("der Chat bleibt dort") == 1
    [info] = [text for kind, text in notes(page) if kind == "info"]
    assert info.startswith("keyed ist nicht erreichbar.") and "Löschen unvollständig" in info


def test_no_reachable_sink_offers_no_delete(client, inst, runner, fake_spine):
    _config(inst, KEYED)
    fake_spine({"rc": 2, "lines": [f"document: {BASE_ID}", "sinks: keyed (cannot be reached: x)",
                                   *ASKED]})
    page = _parsed(_delete(client, [BASE_ID]))
    assert any(text.startswith("Kein Ziel ist erreichbar") for text in _warnings(page))
    assert not page.all('form[action="/chats/delete/confirm"]')
    response = _confirm(client, [BASE_ID])
    assert response.headers["Location"] == "/chats?error=noreach" and runner.current() is None
    [warning] = _warnings(_get(client, error="noreach"))
    assert warning.startswith("Kein Ziel ist erreichbar")


def test_instance_without_sinks_uses_ssot_only(client, inst, runner):
    # The real CLI for the preview: without a sink it previews only with --ssot-only.
    _config(inst)
    assert chats.delete_targets(inst.config_path) == ()
    response = _delete(client, [BASE_ID])
    assert response.status_code == 200, response.get_data(as_text=True)
    page = _parsed(response)
    preview = _preview(page).splitlines()
    assert f"document: {BASE_ID}" in preview and "sinks: none (--ssot-only)" in preview
    assert page.one("[data-card=targets]").text \
        == "Ziele Diese Instanz hat keine Ziele: Gelöscht wird nur in der SSOT."
    confirm = _confirm_form(page)
    assert confirm.one("button").text == "Endgültig löschen"
    assert fields(confirm) == {"id": BASE_ID}                   # no reach
    response = _confirm(client, [BASE_ID])
    assert response.status_code == 303
    argv = _started(runner)
    assert argv == ("delete", BASE_ID, "--yes", "--ssot-only")
    # The real CLI takes that argv (the app adds --config): the chat is gone.
    assert main([*argv, "--config", str(inst.config_path)]) == 0
    assert [row.document_id for row in read_chats(inst.config_path).rows] == [LORA_ID]


def test_a_refused_delete_preview_shows_the_core_s_refusal_in_the_page_language(client, inst,
                                                                                 runner):
    # The real CLI refuses a V1 SSOT (`delete: <why>`, coded): the page says why in its
    # language, and offers no button.
    import sqlite3
    from contextlib import closing
    _config(inst)
    with closing(sqlite3.connect(inst.home / "spine.db")) as con:
        con.execute("CREATE TRIGGER events_no_delete BEFORE DELETE ON events "
                    "BEGIN SELECT RAISE(ABORT, 'x'); END;")
        con.commit()
    response = _delete(client, [BASE_ID])
    assert response.status_code == 422
    page = _parsed(response)
    [failed] = _warnings(page)
    assert failed.endswith(" Diese SSOT hat noch den V1-Trigger, der nur Anhängen erlaubt; sie "
                           "erst in eine neue V2-Datenbank importieren")
    assert not page.all('form[action="/chats/delete/confirm"]')
    [failed] = _warnings(english_page(_delete(in_english(client), [BASE_ID]), 422))
    assert failed.endswith(" this SSOT still has the V1 append-only trigger; import it into a "
                           "fresh V2 database first")
    assert runner.current() is None


def test_none_toomany_stale_start_nothing(client, inst, runner, fake_spine):
    fake_spine({"rc": 2, "lines": ["sinks: main", *ASKED]})
    log = EventLog(inst.home / "spine.db")
    try:    # an incomplete deletion: on the delete list, its events still there
        log.mark_deleted(LORA_ID, [LORA_ID], "2026-11-17T00:00:00+00:00")
    finally:
        log.close()
    assert chats.deletable(inst.config_path) == {BASE_ID, LORA_ID}
    many = [f"perplexity:x{i}" for i in range(201)]
    for path in ("/chats/delete", "/chats/delete/confirm"):
        for ids, code in (([], "none"), (many, "toomany"), ([BASE_ID, "perplexity:nope"], "stale"),
                          (["--all"], "stale")):
            response = _delete(client, ids, path, reach="main")
            assert response.status_code == 303, (path, code)
            assert response.headers["Location"] == f"/chats?error={code}", (path, code)
    assert not (inst.home / "fake.count").exists() and runner.current() is None
    assert _warnings(_get(client, error="none")) == ["Es ist kein Chat ausgewählt."]
    [warning] = _warnings(_get(client, error="toomany"))
    assert warning.startswith("Höchstens 200 Chats auf einmal.")
    # The incomplete deletion is sent: a new run deletes the rest.
    assert _delete(client, [LORA_ID]).status_code == 200
    assert _confirm(client, [LORA_ID], reach=["main"]).status_code == 303
    assert _started(runner) == ("delete", LORA_ID, "--yes")


def test_delete_locked_while_a_job_runs(client, inst, runner, fake_spine):
    fake_spine({"wait_for": "go"}, {})
    runner.start("Lauf", one_step(("sync",)))
    job = runner.current()
    end = time.monotonic() + TIMEOUT
    while "waiting" not in job.tail(100):
        assert time.monotonic() < end
        time.sleep(0.01)
    page = _get(client)
    assert disabled(form(page, "/chats/delete").one("button", text="Ausgewählte löschen …"))
    assert page.one("#run")["hx-get"] == "/run?back=chats"     # the panel polls, back here
    chat = _get(client, "/chats/chat", id=BASE_ID)
    assert disabled(form(chat, "/chats/delete").one("button", text="Löschen …"))
    # The chat's page shows the job's panel too, which returns to that chat.
    assert chat.one("#run")["hx-get"] == f"/run?back=chat&id={BASE_ID}"
    assert fields(chat.one("#run").one('form[action="/run/cancel"]')) == {"back": "chat",
                                                                          "id": BASE_ID}
    for path in ("/chats/delete", "/chats/delete/confirm"):
        response = _delete(client, [BASE_ID], path, reach="main")
        assert response.headers["Location"] == "/chats?error=busy", path
    assert (inst.home / "fake.count").read_text() == "1"        # only the job's call
    assert _warnings(_get(client, error="busy")) == ["Es läuft schon ein Lauf."]
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    page = _get(client)
    assert not disabled(form(page, "/chats/delete").one("button", text="Ausgewählte löschen …"))
    response = client.get(f"{BASE}/run", query_string={"back": "chat", "id": BASE_ID})
    assert response.headers["HX-Redirect"] == f"/chats/chat?id={BASE_ID}"
    response = client.post(f"{BASE}/run/cancel", data={"back": "chat", "id": BASE_ID},
                           headers=OWN)
    assert response.headers["Location"] == f"/chats/chat?id={BASE_ID}"
    chat = _get(client, "/chats/chat", id=BASE_ID)
    delete = form(chat, "/chats/delete")
    assert fields(delete) == {"id": BASE_ID, "back": "chat"}
    assert not disabled(delete.one("button", text="Löschen …"))


def test_cancel_goes_back_to_the_chat_the_preview_came_from(client, inst, fake_spine):
    # "Löschen …" of a chat's page: "Abbrechen" returns there; with more than one chat (a form
    # made by hand), to the list.
    fake_spine(*[{"rc": 2, "lines": [f"document: {BASE_ID}", *ASKED]}] * 2)
    page = _parsed(_delete(client, [BASE_ID], back="chat"))
    assert page.one("a", text="Abbrechen")["href"] == f"/chats/chat?id={BASE_ID}"
    page = _parsed(_delete(client, [BASE_ID, LORA_ID], back="chat"))
    assert page.one("a", text="Abbrechen")["href"] == "/chats"


@needs_git
def test_deleted_chat_leaves_the_list(client, inst, runner, wiki):
    # The real CLI for the preview and the deletion: the chat leaves the list and the home wiki.
    _config(inst, HOME, ENRICH)
    page = _parsed(_delete(client, [BASE_ID]))
    preview = _preview(page).splitlines()
    assert f"document: {BASE_ID}" in preview and "sinks: home" in preview
    assert fields(_confirm_form(page)) == {"id": BASE_ID, "reach": "home"}
    assert _confirm(client, [BASE_ID], reach=["home"]).status_code == 303
    argv = _started(runner)
    assert argv == ("delete", BASE_ID, "--yes")
    assert main([*argv, "--config", str(inst.config_path)]) == 0
    assert not wiki.exists()
    assert _listed(_get(client)) == [LORA_ID]
    assert BASE_ID not in chats.deletable(inst.config_path)


# --- in English -------------------------------------------------------------------------------

# A chat in English (the fixtures' chats have German letters in their turns), and sinks with
# approval = "manual": one that lists it, one that cannot be built, one whose tag filter keeps it
# away.
EN_ID = "perplexity:english"
TEAM = ('\n[hindsight.team]\nurl = "http://h:1"\n[sinks.team]\n'
        'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
        'approval = "manual"\n')
BROKEN = ('\n[hindsight.broken]\nurl = "http://h:1"\n'
          'token_file = "no-such-key"\n[sinks.broken]\n'
          'provider = "hindsight"\nhindsight = "broken"\nbank = "b"\n'
          'approval = "manual"\n')
TAGGED = ('\n[hindsight.tagged]\nurl = "http://h:1"\n[sinks.tagged]\n'
          'provider = "hindsight"\nhindsight = "tagged"\nbank = "t"\n'
          'approval = "manual"\ntags = ["ai"]\n')
LIMITS_EN = ("In Git, the text stays in the history of the home wiki and of every forge wiki.",
             "A Radar sink cannot delete; a copy already sent stays.",
             "Older backups, exports and spine.db.before-restore still contain the chat.",
             "The source files and the archive kept by “Archive raw data” ([archive]) stay where "
             "they are (but the chat is never imported again).")


def _english_chat(inst) -> None:
    """EN_ID with two turns, enriched in the tag "work"."""
    first = make_event(EN_ID, "How do I export my chats?", ts="2026-11-01T00:00:00+00:00",
                       meta={"title": "Exporting chats"})
    answer = make_event(EN_ID, "Use the export.", first.id, role="assistant",
                        ts="2026-11-01T00:01:00+00:00")
    db = inst.home / "spine.db"
    log = EventLog(db)
    try:
        log.append([first, answer])
        put_enrichment(db, log, EN_ID, tags=("work",), title="Chat export")
    finally:
        log.close()


def test_chats_renders_in_english(client, inst):
    # Every chat's deletion incomplete: BASE_ID and EN_ID still in main, LORA_ID named by no run.
    _english_chat(inst)
    db = inst.home / "spine.db"
    runs = RunLog(db)
    try:
        runs.finish(runs.start("delete", "2026-11-17T00:00:00+00:00"), "2026-11-17T00:00:01+00:00",
                    2, {"delete": {"chats": [
                        {"document_id": document_id, "purged": False, "sinks": {},
                         "pending": ["main"]} for document_id in (BASE_ID, EN_ID)]}})
    finally:
        runs.close()
    log = EventLog(db)
    try:
        for document_id in (BASE_ID, LORA_ID, EN_ID):
            log.mark_deleted(document_id, [document_id], "2026-11-17T00:00:00+00:00")
    finally:
        log.close()
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/chats"))
    assert page.one("title").text == "Chats · Spine"
    assert page.one("h2").text == "Chats" and "Everything imported" in page.text
    assert page.one("[data-help]").text.startswith(
        "Every imported chat, including those without a summary yet.")
    assert "Filter: title, ID or summary text" in page.one("form.filter").text
    assert [th.text for th in page.all("th")] == ["Select", "Title", "Source", "Date", "Summary",
                                                  "View"]
    row = _row(page, LORA_ID)
    assert row.one("input[type=checkbox]")["aria-label"] == f"Select: {LORA_TITLE}"
    assert row.one("[data-state]").text == "Deletion incomplete"
    assert "not yet" in [td.text for td in row.all("td")] and row.one("a", text="View")
    assert _row(page, BASE_ID).one("[data-state]").text == "Deletion incomplete: still in main"
    delete = form(page, "/chats/delete")
    assert delete.one("button").text == "Delete selected …"
    assert "First shows what gets deleted and what stays" in delete.text
    # A chat's page marks it, with the note that it is on the delete list.
    page = english_page(client.get(f"{BASE}/chats/chat", query_string={"id": EN_ID}))
    assert _warnings(page) == ["Deletion incomplete: still in main The chat is on the delete "
                               "list; no run imports or sends it any more."]
    page = english_page(client.get(f"{BASE}/chats", query_string={"match": "zzz"}))
    assert "No chat matches this filter." in page.text
    assert page.one("form.filter").one("a", text="No filter")
    for code, text in (
            ("none", "No chat is selected."),
            ("busy", "A run is already in progress."),
            ("stale", "The chats have changed in the meantime. Please reload the page and try "
                      "again."),
            ("unavailable", "The database cannot be read right now; nothing was changed."),
            ("noreach", "No sink can be reached; nothing was deleted. The preview of “Delete …” "
                        "gives the reason for each sink.")):
        page = english_page(client.get(f"{BASE}/chats", query_string={"error": code}))
        assert _warnings(page) == [text], code


def test_chat_renders_in_english(client, inst, runner, fake_spine):
    _english_chat(inst)
    (inst.home / "tags.txt").write_text("ai\nwork\n", encoding="utf-8")
    _config(inst, AUTO, TEAM, BROKEN, TAGGED, ENRICH)
    fake_spine({"wait_for": "go"})
    runner.start("Run", one_step(("sync",)))
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    client = in_english(client)
    # Saving while the job runs: refused, the page with the text typed and every button locked.
    response = client.post(f"{BASE}/chats/edit", headers=OWN, data={
        "id": EN_ID, "sink": "team", "fingerprint": "fp", "body": "My text.\n"})
    page = english_page(response, 422)
    assert page.one("title").text == "Chat · Spine"
    assert page.one("h2").text == "Exporting chats" and page.one("[data-sub]").text == "Chat export"
    assert page.one(f'[data-chat="{EN_ID}"] [data-state]').text \
        == "No summary in the home wiki yet"
    assert page.one(f'[data-chat="{EN_ID}"] span[title=ID]').text == EN_ID
    assert disabled(form(page, "/chats/delete").one("button", text="Delete …"))
    assert ("info", "A run is in progress; Approve, Reject, Save and Delete become available once "
                    "it has finished.") in notes(page)
    targets = page.one("[data-card=targets]")
    assert targets.one("h3").text == "Approvals"
    team = targets.one("[data-sink=team]")
    assert team.one("[data-state]").text == "new"
    assert [button.text for button in team.all("button")] == ["Approve", "Reject"]
    assert team.one("a", text="Preview")["aria-current"] == "true"
    assert targets.one("[data-sink=broken] [data-state]").text == "cannot be read"
    # A sink whose tag filter keeps the chat away.
    assert targets.one("[data-sink=tagged] [data-state]").text == "not up for approval"
    assert ("info", "Not up for approval: the sink still holds the chat back (no summary yet, or "
                    "not in the home wiki yet), or the sink's tag filter leaves it out.") in notes(targets)
    assert page.one("[data-card=preview] h3").text == "What team would get"
    summary = page.one("[data-card=summary]")
    assert summary.one("h3").text == "Summary"
    assert _warnings(summary) == ["Not saved A run is already in progress."]
    assert summary.one("textarea")["aria-label"] == "Summary"
    assert "Applies to every sink that gets this chat" in summary.text
    assert disabled(summary.one("button", text="Save"))
    transcript = page.one("[data-card=transcript]")
    assert transcript.one("summary h3").text == "Conversation"
    assert transcript.chips == ["2 messages"]
    assert [turn.raw_text for turn in transcript.all("pre")] == [
        "User: How do I export my chats?", "Assistant: Use the export."]
    assert page.one("a", text="Back to approvals") and page.one("a", text="Back to chats")
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    # The preview of a sink that takes no approvals; of one that cannot be built.
    for sink, title in (("main", "This chat does not exist for this sink "),
                        ("broken", "What the sink would get cannot be shown ")):
        page = english_page(client.get(f"{BASE}/chats/chat", query_string={"id": EN_ID,
                                                                           "sink": sink}))
        assert [text for text in _warnings(page) if text.startswith(title)], sink
    page = english_page(client.get(f"{BASE}/chats/chat", query_string={"id": "perplexity:nope"}),
                        404)
    assert _warnings(page) == ["This chat does not exist unknown document: perplexity:nope"]


def test_delete_preview_renders_in_english(client, inst, runner, fake_spine):
    radar = ('\n[sinks.radar]\nprovider = "radar"\nbase_url = "http://x"\n'
             'bank = "r"\napi_key_file = "no-such-key"\n')
    _config(inst, AUTO, radar, KEYED)
    errors = {t.name: t.error for t in chats.delete_targets(inst.config_path)}
    fake_spine({"rc": 2, "lines": [f"document: {LORA_ID}", "sinks: main, radar, keyed",
                                   *ASKED]},
               {"rc": 2, "lines": [f"document: {LORA_ID}", f"document: {BASE_ID}", *ASKED]},
               {"rc": 0, "lines": ["delete: something odd"]},
               {"rc": 2, "lines": [f"document: {LORA_ID}", *ASKED]},
               {"rc": 2, "lines": [f"document: {LORA_ID}", *ASKED]})
    client = in_english(client)
    page = english_page(_delete(client, [LORA_ID]))
    assert page.one("title").text == "Delete? · Spine"
    assert page.one("h2").text == "Delete this chat?"
    assert page.one("[data-card=preview] h3").text == "Preview"
    assert page.one("[data-card=targets] h3").text == "Sinks"
    assert _targets(page) == {
        "main": "main deletes the chat",
        "radar": " ".join(f"radar unreachable: {errors['radar']} · cannot delete anyway; a copy "
                          f"already sent stays".split()),
        "keyed": " ".join(f"keyed unreachable: {errors['keyed']} · skipped, the chat stays "
                          f"there".split())}
    assert "What stays " + " ".join(LIMITS_EN) in _warnings(page)
    [info] = [text for kind, text in notes(page) if kind == "info"]
    assert info == ("keyed cannot be reached, so this deletion only reaches the other sinks and "
                    "stays incomplete: no run sends what it deletes any more, and the list shows "
                    "“Deletion incomplete” until deleting again also reaches keyed.")
    assert _confirm_form(page).one("button").text == "Delete from the reachable sinks"
    assert page.one("a", text="Cancel")["href"] == "/chats"
    # Every sink reachable, two chats.
    _config(inst, AUTO)
    page = english_page(_delete(client, [LORA_ID, BASE_ID]))
    assert page.one("h2").text == "Delete 2 chats?"
    assert _confirm_form(page).one("button").text == "Delete permanently"
    # A preview the core did not end with its question.
    page = english_page(_delete(client, [LORA_ID]), 422)
    assert _warnings(page)[0].startswith("The preview could not be created; nothing was "
                                         "deleted.")
    # No sink reachable; no sink at all.
    _config(inst, KEYED)
    page = english_page(_delete(client, [LORA_ID]))
    assert ("No sink can be reached Nothing can be deleted until at least one sink can be "
            "reached; each sink above says why (see the wiki or bank in the settings)."
            ) in _warnings(page)
    _config(inst)
    page = english_page(_delete(client, [LORA_ID]))
    assert page.one("[data-card=targets]").text \
        == "Sinks This instance has no sinks, so deleting only affects the SSOT."
    # The job's title is in the language of the request that starts it.
    assert _confirm(client, [LORA_ID]).status_code == 303
    job = runner.current()
    assert job is not None and job.title == "Delete"
    assert job.wait(TIMEOUT)


def test_the_language_switch_on_a_chats_page_stays_on_the_chat(client, inst):
    # The switcher returns to the chat's page with its chat and sink (run_panel.RUN_BACK names
    # them), not to /chats/chat without its chat (a 404); a one-shot notice (saved) is not
    # shown again.
    _config(inst, AUTO, TEAM)
    page = _get(client, "/chats/chat", id=BASE_ID, sink="team", saved="1")
    target = page.one("form[action='/language'] input[name=next]")["value"]
    assert urlsplit(target).path == "/chats/chat"
    assert parse_qs(urlsplit(target).query) == {"id": [BASE_ID], "sink": ["team"]}
    response = client.post(f"{BASE}/language", data={"lang": "en", "next": target}, headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == target
    response = client.get(f"{BASE}{target}")         # the chat has German turns
    assert response.status_code == 200
    page = _parsed(response)
    assert page.one("html")["lang"] == "en" and BASE_TITLE in page.text
    # A page that keeps no parameter drops them all, its one-shot notice as well.
    page = _get(client, "/chats", error="busy")
    assert page.one("form[action='/language'] input[name=next]")["value"] == "/chats"
