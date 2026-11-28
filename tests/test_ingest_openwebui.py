# tests/test_ingest_openwebui.py
import json
import lzma
import re
import shutil
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest

from spine.archive import Archive
from spine.branches import enumerate_branches
from spine.cli import main
from spine.ingest import FetchSettings, IngestEntry, IngestRun, StrictAbort, ingest_path
from spine.log import EventLog
from spine.normalizer.openwebui import OpenWebUINormalizer
from spine.normalizer.base import FetchError
from spine.normalizer.openwebui_api import FETCH_FILE
from spine.schema import compute_document_id
from tests.cli_helpers import hindsight_sink
from tests.helpers import FakeResponse, ScriptedServer, copy_to, read_events, scripted_reply

FIX = Path(__file__).parent / "fixtures" / "openwebui"
ING = "2026-11-25T00:00:00+00:00"
# the fixtures that parse; the unknown-details one is rejected
ACCEPTED = ("chat-export-attachments.json", "chat-export-basic.json", "chat-export-details.json",
            "chat-export-output-only.json")
DOC_A = compute_document_id("openwebui", "aaaaaaaa-0000-4000-8000-000000000001")
DOC_E = compute_document_id("openwebui", "eeeeeeee-0000-4000-8000-000000000005")


def _folder(tmp_path, name="openwebui"):
    """A copy of the accepted fixtures in a folder of their own (ingest removes them)."""
    d = tmp_path / name
    d.mkdir()
    for f in ACCEPTED:
        copy_to(d, FIX / f)
    return d


def test_ingest_appends_events_and_consumes_the_files(tmp_path):
    d = _folder(tmp_path)
    (d / "notes.json").write_text('{"foo": 1}', encoding="utf-8")   # not on the glob
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(d, source="openwebui", log=log, now=ING)
    # basic 10 + output-only 3 + attachments 3 (one leaf) + details 6
    assert (summary.n_files, summary.n_new, summary.n_rejected, summary.n_removed) == \
        (4, 22, 0, 4)
    assert sorted(p.name for p in d.iterdir()) == ["notes.json"]
    log.close()


def test_second_ingest_of_the_same_content_is_all_duplicates(tmp_path):
    log = EventLog(tmp_path / "t.db")
    first = ingest_path(_folder(tmp_path, "one"), source="openwebui", log=log, now=ING)
    second = ingest_path(_folder(tmp_path, "two"), source="openwebui", log=log, now=ING)
    assert (first.n_new, second.n_new, second.n_duplicate) == (22, 0, 22)
    log.close()


def test_regenerated_answer_is_a_branch_and_the_attachment_a_turn(tmp_path):
    log = EventLog(tmp_path / "t.db")
    ingest_path(_folder(tmp_path), source="openwebui", log=log, now=ING)
    branches = enumerate_branches(log.events_for_document(DOC_A))
    assert [[t.content for t in b.turns] for b in branches] == [
        ["How do I list files?", "Use ls.", "Thanks, and hidden files?", "Hello?", "Use ls -a."],
        ["How do I list files?", "Try ls -la."],
    ]
    turns = [t.content for t in enumerate_branches(log.events_for_document(DOC_E))[0].turns]
    assert turns == ["What does this script do?",
                     "#!/bin/sh\n# start the services\nset -e\necho starting\n",
                     "It starts the services."]
    log.close()


def test_unknown_details_file_is_rejected_and_stays(tmp_path):
    d = tmp_path / "openwebui"
    d.mkdir()
    copy_to(d, FIX / "chat-export-unknown-details.json")
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(d, source="openwebui", log=log, now=ING)
    assert (summary.n_rejected, summary.n_new, summary.n_removed) == (1, 0, 0)
    assert "mystery" in summary.rejected[0][1]
    assert (d / "chat-export-unknown-details.json").exists()
    log.close()


# --- the archive: newest download plus a backup on loss ---------------------------------------

def _without(fixture, drop):
    """The fixture's chats with `drop(chats)` applied, as JSON text."""
    chats = json.loads((FIX / fixture).read_text(encoding="utf-8"))
    drop(chats)
    return json.dumps(chats)


def _upload(tmp_path, n, text):
    d = tmp_path / f"in{n}"
    d.mkdir()
    (d / "chat-export-1.json").write_text(text, encoding="utf-8")
    return d


def test_ingest_keeps_the_newest_download_under_the_source_name(tmp_path):
    d = tmp_path / "in"
    d.mkdir()
    copy_to(d, FIX / "chat-export-basic.json")
    log = EventLog(tmp_path / "t.db")
    s = ingest_path(d, source="openwebui", name="home", log=log, now=ING,
                    archive=Archive(tmp_path / "arc"))
    log.close()
    assert (s.n_archived, s.n_removed, s.unarchived) == (1, 1, [])
    assert [p.name for p in (tmp_path / "arc" / "openwebui").iterdir()] == ["home"]
    main = tmp_path / "arc" / "openwebui" / "home" / "chat-export.json.xz"
    assert [p.name for p in main.parent.iterdir()] == [main.name]
    assert lzma.decompress(main.read_bytes()) == (FIX / "chat-export-basic.json").read_bytes()


def test_an_upload_that_drops_a_chat_leaves_one_backup(tmp_path):
    log, arc = EventLog(tmp_path / "t.db"), Archive(tmp_path / "arc")
    basic = (FIX / "chat-export-basic.json").read_text(encoding="utf-8")
    ingest_path(_upload(tmp_path, 1, basic), source="openwebui", name="home", log=log,
                now=ING, archive=arc)
    fewer = _without("chat-export-basic.json", lambda chats: chats.pop())
    s = ingest_path(_upload(tmp_path, 2, fewer), source="openwebui", name="home", log=log,
                    now=ING, archive=arc)
    log.close()
    assert (s.n_archived, s.n_rejected) == (1, 0)
    folder = tmp_path / "arc" / "openwebui" / "home"
    backups = [p for p in folder.iterdir() if p.name != "chat-export.json.xz"]
    assert len(backups) == 1
    assert lzma.decompress(backups[0].read_bytes()).decode("utf-8") == basic
    assert lzma.decompress((folder / "chat-export.json.xz").read_bytes()).decode() == fewer


def test_an_upload_lacking_an_attachment_text_leaves_one_backup(tmp_path):
    def drop_text(chats):
        [f] = [f for f in chats[0]["chat"]["history"]["messages"]["e-u1"]["files"]
               if f["id"] == "file-sh"]
        del f["file"]["data"]["content"]

    log, arc = EventLog(tmp_path / "t.db"), Archive(tmp_path / "arc")
    full = (FIX / "chat-export-attachments.json").read_text(encoding="utf-8")
    ingest_path(_upload(tmp_path, 1, full), source="openwebui", name="home", log=log, now=ING,
                archive=arc)
    lacking = _without("chat-export-attachments.json", drop_text)
    s = ingest_path(_upload(tmp_path, 2, lacking), source="openwebui", name="home", log=log,
                    now=ING, archive=arc)
    log.close()
    assert (s.n_archived, s.n_rejected) == (1, 0)
    folder = tmp_path / "arc" / "openwebui" / "home"
    backups = [p for p in folder.iterdir() if p.name != "chat-export.json.xz"]
    assert len(backups) == 1
    assert lzma.decompress(backups[0].read_bytes()).decode("utf-8") == full


# --- the fetch before the folder is read (IngestRun) ---

KEY = "sk-SECRET123"
URL = "https://ai.example"
BASIC = FIX / "chat-export-basic.json"      # 10 events


@pytest.fixture
def fetches(monkeypatch):
    """Replace the openwebui fetch: each call is recorded as (url, key, timeout, folder) and
    then does what `fetches.do` says: write `BASIC` as the fetched file (the default), return
    None (no chats) or raise the exception it holds."""
    calls = []

    class Fake:
        do = "write"

        @staticmethod
        def fetch(url, api_key, timeout, folder):
            calls.append((url, api_key, timeout, folder))
            if isinstance(Fake.do, Exception):
                raise Fake.do
            if Fake.do == "write":
                return Path(shutil.copy(BASIC, folder / FETCH_FILE))
            return None

    monkeypatch.setattr(OpenWebUINormalizer, "fetch", staticmethod(Fake.fetch))
    Fake.calls = calls
    return Fake


def _run(tmp_path, entry, strict=False):
    """IngestRun of `entry` into a new log: (its summaries, the events in the log)."""
    with closing(EventLog(tmp_path / "t.db")) as log:
        run = IngestRun([entry], log=log, strict=strict, now=ING)
        summaries = [s for _, s in run.ingest()]
        return summaries, read_events(log)


def _entry(folder, env="OWUI_KEY", file=None, timeout=None):
    return IngestEntry(str(folder), "openwebui", "home",
                       FetchSettings(URL, env, file, timeout))


def test_fetch_runs_before_the_folder_is_read(tmp_path, monkeypatch, fetches):
    monkeypatch.setenv("OWUI_KEY", KEY)
    folder = tmp_path / "home"
    folder.mkdir()
    [s], events = _run(tmp_path, _entry(folder))
    assert fetches.calls == [(URL, KEY, None, folder)]     # None: the fetch's own default
    assert (s.n_files, s.n_new, s.n_rejected, s.n_removed) == (1, 10, 0, 1)
    assert len(events) == 10 and {e.meta["source_name"] for e in events} == {"home"}
    assert list(folder.iterdir()) == []          # the fetched file is in: removed
    # A timeout given is the fetch's.
    _run(tmp_path, _entry(folder, timeout=7.5))
    assert fetches.calls[-1][2] == 7.5


def test_no_chats_is_no_rejection(tmp_path, monkeypatch, fetches):
    monkeypatch.setenv("OWUI_KEY", KEY)
    fetches.do = None
    folder = tmp_path / "home"
    folder.mkdir()
    [s], events = _run(tmp_path, _entry(folder))
    assert (s.n_files, s.n_rejected, s.rejected, events) == (0, 0, [], [])


def test_an_entry_without_fetch_fetches_nothing(tmp_path, fetches):
    folder = tmp_path / "home"
    folder.mkdir()
    _run(tmp_path, IngestEntry(str(folder), "openwebui", "home"))
    assert fetches.calls == []


def test_fetch_failure_is_one_rejection_uploads_still_ingested(tmp_path, monkeypatch,
                                                               fetches):
    monkeypatch.setenv("OWUI_KEY", KEY)
    reason = f"cannot fetch {URL}: HTTP 403 Forbidden; check ..."
    fetches.do = FetchError(reason)
    folder = tmp_path / "home"
    folder.mkdir()
    copy_to(folder, BASIC, "chat-export-1795507957387.json")      # an upload
    [s], events = _run(tmp_path, _entry(folder))
    assert s.rejected == [(URL, reason)]
    assert (s.n_files, s.n_rejected, s.n_new, s.n_removed) == (2, 1, 10, 1)
    assert len(events) == 10


def test_fetch_failure_strict_aborts(tmp_path, monkeypatch, fetches):
    monkeypatch.setenv("OWUI_KEY", KEY)
    fetches.do = FetchError(f"cannot fetch {URL}: HTTP 500 Internal Server Error")
    folder = tmp_path / "home"
    folder.mkdir()
    copy_to(folder, BASIC, "chat-export-1.json")
    with closing(EventLog(tmp_path / "t.db")) as log:
        run = IngestRun([_entry(folder)], log=log, strict=True, now=ING)
        with pytest.raises(StrictAbort) as exc:
            list(run.ingest())
        assert read_events(log) == []            # stopped before the folder
        assert run.total.n_files == 0
    assert str(exc.value) == (f"strict abort [home {folder}]: {URL}: cannot fetch {URL}: "
                              f"HTTP 500 Internal Server Error")
    assert (folder / "chat-export-1.json").exists()


@pytest.mark.parametrize("strict", [False, True])
def test_unreadable_key_is_a_rejection(tmp_path, fetches, strict):
    folder = tmp_path / "home"
    folder.mkdir()
    missing = tmp_path / "secrets" / "key"
    entry = _entry(folder, env=None, file=str(missing))
    reason = f"the api_key file {str(missing)!r} cannot be read (No such file or directory)"
    if strict:
        with closing(EventLog(tmp_path / "t.db")) as log:
            with pytest.raises(StrictAbort, match=re.escape(f"{URL}: {reason}")):
                list(IngestRun([entry], log=log, strict=True, now=ING).ingest())
    else:
        [s], _ = _run(tmp_path, entry)
        assert s.rejected == [(URL, reason)]
        assert (s.n_files, s.n_rejected) == (1, 1)
    assert fetches.calls == []


def test_unset_key_env_is_a_rejection(tmp_path, monkeypatch, fetches):
    monkeypatch.delenv("OWUI_KEY", raising=False)
    folder = tmp_path / "home"
    folder.mkdir()
    [s], _ = _run(tmp_path, _entry(folder))
    assert s.rejected == [(URL, "api_key_env OWUI_KEY is not set")]
    assert fetches.calls == []


def _config(tmp_path, url, more=""):
    """A spine.toml with one openwebui source `home` that fetches from `url` with the key in
    secrets/home-key."""
    (tmp_path / "secrets").mkdir(exist_ok=True)
    (tmp_path / "secrets" / "home-key").write_text(KEY + "\n", encoding="utf-8")
    (tmp_path / "home").mkdir(exist_ok=True)
    cfg = tmp_path / "spine.toml"
    cfg.write_text(f'db = "t.db"\n[[sources]]\nname = "home"\nformat = "openwebui"\n'
                   f'path = "home"\nurl = "{url}"\napi_key_file = "secrets/home-key"\n'
                   f'{more}', encoding="utf-8")
    return cfg


@pytest.mark.parametrize("command", ["ingest", "run"])
def test_spine_fetches_from_the_instance(tmp_path, capsys, monkeypatch, command):
    chats = json.loads(BASIC.read_text(encoding="utf-8"))
    server = ScriptedServer({"/api/v1/chats/all": scripted_reply(
        200, "".join(json.dumps(c) + "\n" for c in chats), "application/x-ndjson")})
    # `run` syncs to a sink, too: its posts (anywhere but the server) are answered here.
    real, posted = urllib.request.urlopen, []

    def urlopen(req, timeout):
        if req.full_url.startswith(server.url):
            return real(req, timeout=timeout)
        posted.append(req.full_url)
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    try:
        cfg = _config(tmp_path, server.url, "timeout = 5\n" + hindsight_sink())
        assert main([command, "--config", str(cfg)]) == 0
    finally:
        server.close()
    out = capsys.readouterr().out
    assert f"  [home] {tmp_path / 'home'}: n_files=1 n_new=10 " in out
    assert server.requests == [("/api/v1/chats/all", f"Bearer {KEY}")]
    assert KEY not in out
    assert list((tmp_path / "home").iterdir()) == []
    assert bool(posted) == (command == "run")


def test_spine_reports_a_failed_fetch(tmp_path, capsys):
    server = ScriptedServer({"/api/v1/chats/all": scripted_reply(403, {"detail": "no"})})
    try:
        cfg = _config(tmp_path, server.url)
        log = tmp_path / "errors.log"
        assert main(["ingest", "--config", str(cfg), "--error-log", str(log)]) == 2
    finally:
        server.close()
    out = capsys.readouterr().out
    assert f"    REJECTED {server.url}: cannot fetch {server.url}: HTTP 403 Forbidden; " in out
    assert "API_KEYS_ALLOWED_ENDPOINTS" in out
    assert KEY not in out and KEY not in log.read_text(encoding="utf-8")


def test_missing_folder_is_not_fetched(tmp_path, monkeypatch):
    """A source whose folder is not there sends no request: ingest_path rejects the folder
    once, as for any source."""
    monkeypatch.setenv("OWUI_KEY", KEY)
    server = ScriptedServer({"/api/v1/chats/all": scripted_reply(200, "[]")})
    folder = tmp_path / "missing"
    try:
        entry = IngestEntry(str(folder), "openwebui", "home",
                            FetchSettings(server.url, "OWUI_KEY", None, None))
        [s], _ = _run(tmp_path, entry)
    finally:
        server.close()
    assert server.requests == []
    assert (s.n_files, s.n_rejected) == (1, 1)
    assert s.rejected[0][0] == str(folder)


def test_a_value_error_inside_the_fetch_is_no_rejection(tmp_path, monkeypatch, fetches):
    """Only the key's ValueError is a rejection: one from the fetch is a bug and stays loud."""
    monkeypatch.setenv("OWUI_KEY", KEY)
    fetches.do = ValueError("a bug")
    folder = tmp_path / "home"
    folder.mkdir()
    with pytest.raises(ValueError, match="a bug"):
        _run(tmp_path, _entry(folder))


@pytest.mark.parametrize("strict", [False, True])
def test_a_file_as_path_with_url_is_a_rejection(tmp_path, monkeypatch, fetches, strict):
    """A `url` needs a folder to fetch into: a path that is a file sends no request and is one
    rejection (with `strict`, StrictAbort); the file itself is still read."""
    monkeypatch.setenv("OWUI_KEY", KEY)
    file = copy_to(tmp_path, BASIC, "chat-export-1.json")
    entry = _entry(file)
    reason = f"`url` needs a folder; {file} is a file"
    if strict:
        with closing(EventLog(tmp_path / "t.db")) as log:
            with pytest.raises(StrictAbort) as exc:
                list(IngestRun([entry], log=log, strict=True, now=ING).ingest())
            assert read_events(log) == []
        assert str(exc.value) == f"strict abort [home {file}]: {URL}: {reason}"
    else:
        [s], events = _run(tmp_path, entry)
        assert s.rejected == [(URL, reason)]
        assert (s.n_files, s.n_rejected, s.n_new) == (2, 1, 10)
        assert len(events) == 10
    assert fetches.calls == []
