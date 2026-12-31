"""spine_app.release_check: the latest release of Dr.Thimble as GitHub names it, kept for a day.
Nothing here asks the internet."""
import http.client
import io
import json
import os
import stat
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError

import pytest

from spine_app.release_check import (LATEST_URL, CheckError, CheckState, HttpsOnly, Release, due,
                                     fetch_latest, newer, parse_release, read_state, refresh)

NOW = datetime(2027, 1, 14, 12, 0, tzinfo=UTC)


def answer(build="27a14p20", **changes) -> bytes:
    data = {"tag_name": f"build-{build}",
            "body": "Finds more.\r\n\r\nHolds [Spine 2.4.0](https://example.com).",
            "assets": [{"name": f"DrThimble-{build}.zip", "size": 2235242,
                        "digest": "sha256:" + "ab" * 32}, {"name": "SHA256SUMS"}]}
    return json.dumps({**data, **changes}).encode()


# --- GitHub's answer --------------------------------------------------------------------------

def test_a_release_is_its_build_and_the_first_paragraph():
    release = parse_release(answer())
    assert release == Release("27a14p20", "Finds more.", "ab" * 32, 2235242)
    assert release.zip_url == ("https://github.com/drthimble/drthimble/releases/download/"
                               "build-27a14p20/DrThimble-27a14p20.zip")
    assert release.url == "https://github.com/drthimble/drthimble/releases/tag/build-27a14p20"
    assert parse_release(answer(body=None)).notes == ""
    assert len(parse_release(answer(body="x" * 9000)).notes) == 500


@pytest.mark.parametrize("digest", [None, "", "md5:abcd", "sha256:short", 7])
def test_a_release_without_a_usable_digest_is_still_told(digest):
    asset = {"name": "DrThimble-27a14p20.zip", "size": 1, "digest": digest}
    assert parse_release(answer(assets=[asset])).sha256 is None


@pytest.mark.parametrize("body", [
    b"<html>Sign in to the hotel's wifi</html>", b"", b"[]", b"\xff",
    answer(tag_name="v2.4.0"), answer(tag_name=None), answer(tag_name="build-27a14p20/../x"),
    answer(tag_name="build-27a14p20\n"),
    answer(assets=[]), answer(assets=None), answer(assets=["x"]),
    answer(assets=[{"name": "DrThimble-27a14p21.zip"}])])
def test_an_answer_that_is_no_release_of_ours_is_an_error(body):
    with pytest.raises(CheckError) as failed:
        parse_release(body)
    assert failed.value.kind == "answer"


def test_the_request_tells_nothing_about_the_user():
    asked = []

    def urlopen(request, timeout):
        asked.append((request, timeout))
        return io.BytesIO(answer())

    assert fetch_latest(urlopen).build == "27a14p20"
    [(request, timeout)] = asked
    assert request.full_url == LATEST_URL and timeout == 10.0
    assert dict(request.header_items()) == {"Accept": "application/vnd.github+json",
                                            "User-agent": "drthimble"}


@pytest.mark.parametrize("failure", [
    URLError("no route"), TimeoutError("timed out"), http.client.IncompleteRead(b""),
    HTTPError(LATEST_URL, 403, "rate limit exceeded", None, None),
    ValueError("proxy URL with no authority"),
    UnicodeEncodeError("idna", "x", 0, 1, "label too long")])
def test_a_request_that_fails_is_unreachable(failure):
    def urlopen(request, timeout):
        raise failure

    with pytest.raises(CheckError) as failed:
        fetch_latest(urlopen)
    assert failed.value.kind == "unreachable" and failed.value.detail


def test_a_proxy_setting_that_is_none_is_unreachable(monkeypatch):
    monkeypatch.setenv("https_proxy", "http:/proxy:8080")
    with pytest.raises(CheckError) as failed:
        fetch_latest()
    assert failed.value.kind == "unreachable"


def test_the_reason_is_the_systems_words_alone():
    def urlopen(request, timeout):
        raise URLError(ConnectionRefusedError(61, "Connection refused"))

    with pytest.raises(CheckError) as failed:
        fetch_latest(urlopen)
    assert failed.value.detail == "Connection refused"


def test_a_redirect_leaves_https_never():
    request = urllib.request.Request(LATEST_URL)
    with pytest.raises(URLError):
        HttpsOnly().redirect_request(request, None, 302, "Found", {}, "http://example.com/")
    assert HttpsOnly().redirect_request(request, None, 302, "Found", {}, "https://example.com/")


# --- kept and due -----------------------------------------------------------------------------

def fails(kind="unreachable"):
    def fetch():
        raise CheckError(kind, "no route")
    return fetch


def never():
    raise AssertionError("asked")


def test_a_check_is_kept_for_a_day(tmp_path):
    folder = tmp_path / "updates"
    assert read_state(folder) == CheckState() and not folder.exists()
    release = Release("27a14p20", "Finds more.", "ab" * 32, 7)
    found = refresh(folder, now=NOW, fetch=lambda: release)
    assert found == CheckState(NOW, release)
    assert read_state(folder) == found
    assert refresh(folder, now=NOW + timedelta(hours=23), fetch=never) == found
    assert not due(found, NOW + timedelta(hours=23)) and due(found, NOW + timedelta(hours=24))
    later = refresh(folder, now=NOW, force=True, fetch=lambda: Release("27a15p20", ""))
    assert later.release.build == "27a15p20"


def test_a_failed_check_waits_an_hour_and_keeps_what_is_known(tmp_path):
    refresh(tmp_path, now=NOW, fetch=lambda: Release("27a14p20", ""))
    day = NOW + timedelta(days=1)
    failed = refresh(tmp_path, now=day, fetch=fails())
    assert failed == CheckState(day, Release("27a14p20", ""), "unreachable", "no route")
    assert read_state(tmp_path) == failed
    assert not due(failed, day + timedelta(minutes=59)) and due(failed, day + timedelta(hours=1))


def test_a_check_from_the_future_is_due():
    assert due(CheckState(NOW + timedelta(days=90)), NOW)
    assert due(CheckState(), NOW)


KEPT = ('{"checked_at": "2027-01-14T12:00:00+00:00", "build": "27a14p20", "sha256": null, '
        '"size": %s, "notes": "%s"}')


@pytest.mark.parametrize("text", ["", "[]", "{", '{"checked_at": 3}', '{"checked_at": "soon"}',
                                  '{"checked_at": "2027-01-14T12:00:00"}',
                                  '{"checked_at": "2027-01-14T12:00:00+00:00", "build": "x"}',
                                  KEPT % ("1e999", "x"), KEPT % ("Infinity", "x"),
                                  KEPT % ("[]", "x")])
def test_a_broken_file_counts_as_never_checked(tmp_path, text):
    (tmp_path / "check.json").write_text(text, encoding="utf-8")
    assert read_state(tmp_path) == CheckState()


def test_a_text_no_page_could_send_is_made_harmless(tmp_path):
    # Half of a surrogate pair is valid JSON, but no UTF-8.
    (tmp_path / "check.json").write_text(KEPT % ("1", "a\\ud800b"), encoding="utf-8")
    assert read_state(tmp_path).release.notes == "a?b"
    (tmp_path / "check.json").write_text(
        '{"checked_at": "2027-01-14T12:00:00+00:00", "error": "answer", "detail": "a\\ud800b"}',
        encoding="utf-8")
    assert read_state(tmp_path).detail == "a?b"
    assert parse_release(answer(body="a\ud800b")).notes == "a?b"


def test_a_folder_that_cannot_be_written_does_not_stop_the_check(tmp_path):
    (tmp_path / "updates").write_text("a file", encoding="utf-8")
    state = refresh(tmp_path / "updates", now=NOW, fetch=lambda: Release("27a14p20", ""))
    assert state.release.build == "27a14p20"


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_the_folder_is_the_users_alone(tmp_path):
    refresh(tmp_path / "updates", now=NOW, fetch=lambda: Release("27a14p20", ""))
    assert stat.S_IMODE((tmp_path / "updates").stat().st_mode) == 0o700


def test_a_second_tab_neither_asks_nor_waits(tmp_path):
    # Each waiting page would hold one of the server's few threads.
    began, go_on = threading.Event(), threading.Event()

    def slow():
        began.set()
        assert go_on.wait(10)
        return Release("27a14p20", "")

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(refresh, tmp_path, now=NOW, fetch=slow)
        assert began.wait(10)
        try:
            assert refresh(tmp_path, now=NOW, fetch=never) == CheckState()
        finally:
            go_on.set()
        assert first.result(10).release.build == "27a14p20"


def test_impatient_clicks_on_check_now_ask_once(tmp_path):
    asked = []

    def slow():
        asked.append(1)
        time.sleep(0.3)
        return Release("27a14p20", "")

    with ThreadPoolExecutor(4) as pool:
        clicks = [pool.submit(refresh, tmp_path, force=True, fetch=slow) for _ in range(4)]
        states = [click.result(10) for click in clicks]
    assert len(asked) == 1 and {state.release.build for state in states} == {"27a14p20"}
    refresh(tmp_path, force=True, fetch=slow)       # a click after that asks again
    assert len(asked) == 2


@pytest.mark.parametrize("build, found", [("26l30o11", True), ("27a14p20", False),
                                          ("27a14p21", False), (None, False),
                                          ("26l30o26.dev", False)])
def test_newer_compares_the_builds(build, found):
    state = CheckState(NOW, Release("27a14p20", ""))
    assert (newer(state, build) is not None) is found
    assert newer(CheckState(), build) is None
