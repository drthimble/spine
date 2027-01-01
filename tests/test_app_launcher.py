"""spine_app.launcher: the port, a running instance, the browser, the server and quitting. The
tests of the port, of a running instance and of main's refusals run without the app extra; the
ones that start the server, or get past main's check of the extra, skip without it."""
import builtins
import errno
import hashlib
import hmac
import http.client
import http.server
import json
import logging
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from spine_app import launcher, running
from spine_app.companions import COLLICULUS, THALAMUS, CompanionError
from spine_app.instance import InstanceLock, load_or_create_secret, open_instance, try_lock
from spine_app.names import MINIMAL_CONFIG
from spine_app.update_helper import _only_one
from tests.app_helpers import fake_thalamus, wait_until  # noqa: F401
from tests.helpers import alive

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
FAKE = Path(__file__).resolve().parent / "app_fake_spine.py"


def _needs_the_extra():
    pytest.importorskip("flask")
    pytest.importorskip("waitress")


@pytest.fixture(autouse=True)
def _restore_logging():
    """configure_logging (also through main) adds a handler to the loggers spine_app and
    waitress: remove and close it after the test, so no test logs into another one's folder."""
    loggers = [logging.getLogger(name) for name in ("spine_app", "waitress")]
    saved = [(logger, logger.level, list(logger.handlers)) for logger in loggers]
    yield
    for logger, level, handlers in saved:
        for handler in [h for h in logger.handlers if h not in handlers]:
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(level)


def _config(tmp_path, text=MINIMAL_CONFIG) -> Path:
    """A spine.toml holding `text` in a folder of its own: the instance of --config."""
    folder = tmp_path / "inst"
    folder.mkdir()
    config = folder / "spine.toml"
    config.write_text(text, encoding="utf-8")
    return config


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def _write_app_json(inst, port, pid=12345):
    inst.app_json.write_text(json.dumps({"port": port, "pid": pid, "instance": inst.instance_id}),
                             encoding="utf-8")


def _must_not_serve(*args, **kwargs):
    pytest.fail("main started a server")


def _no_browser(url):
    pytest.fail("the test would have opened a browser")


def _proof(secret, nonce):
    """The answer to the challenge `nonce` of a server that holds `secret`, computed here from the
    wire format (not by the app's code): HMAC-SHA256 over "spine-app health <nonce>"."""
    return hmac.new(secret.encode(), b"spine-app health " + nonce.encode(),
                    hashlib.sha256).hexdigest()


@pytest.fixture
def stub():
    """A small HTTP server in a thread whose GET /health answers like a running app: with
    `stub.answer` (JSON) and, once `stub.secret` is set, the proof of that secret for the request's
    nonce; `stub.proof`, when set, is sent as the proof instead. `stub.nonces` collects the nonces
    asked; `stub.port` is its port."""
    state = SimpleNamespace(answer={}, secret=None, proof=None, nonces=[])

    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            nonce = parse_qs(url.query).get("nonce", [None])[0]
            state.nonces.append(nonce)
            answer = dict(state.answer)
            if state.proof is not None:
                answer["proof"] = state.proof
            elif state.secret is not None and nonce is not None:
                answer["proof"] = _proof(state.secret, nonce)
            body = json.dumps(answer).encode()
            self.send_response(200 if url.path == "/health" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer((HOST, 0), Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.port = server.server_address[1]
    yield state
    server.shutdown()
    server.server_close()
    thread.join()


def _in_thread(target, *args, **kwargs):
    """Run target(*args, **kwargs) in a thread; returns the thread and a list that receives the
    result, or the exception it raised."""
    outcome = []

    def run():
        try:
            outcome.append(target(*args, **kwargs))
        except BaseException as exc:     # reported by the test, not swallowed
            outcome.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def _exchange(conn, method, path, **headers):
    """One request on `conn`: (status, headers, body as text)."""
    conn.request(method, path, headers=headers)
    response = conn.getresponse()
    return response.status, response.msg, response.read().decode()


def _request(port, method, path, **headers):
    """One request to 127.0.0.1:`port` on a connection of its own."""
    with closing(http.client.HTTPConnection(HOST, port, timeout=5)) as conn:
        return _exchange(conn, method, path, **headers)


def _check_running(inst, port, secret):
    status, _, body = _request(port, "GET", "/health")
    assert status == 200
    assert json.loads(body) == {"app": "spine-app", "instance": inst.instance_id}
    assert (json.loads(inst.app_json.read_text(encoding="utf-8"))
            == {"port": port, "pid": os.getpid(), "instance": inst.instance_id})
    assert running.find_running(inst, secret) == port  # a second start would hand over


@contextmanager
def _quitting(port, secret):
    """Quit the app the way a browser does: /start with the key, then POST /quit from the app's
    own page with the cookie, on one keep-alive connection, beside an idle second one. Both stay
    open while the block runs, as a browser keeps them: the server must close them itself to
    stop."""
    with closing(http.client.HTTPConnection(HOST, port, timeout=5)) as idle, \
            closing(http.client.HTTPConnection(HOST, port, timeout=5)) as tab:
        assert _exchange(idle, "GET", "/health")[0] == 200
        status, headers, _ = _exchange(tab, "GET", f"/start?key={secret}")
        assert status == 303
        cookie = headers["Set-Cookie"].split(";")[0]
        status, _, body = _exchange(tab, "POST", "/quit", Origin=f"http://{HOST}:{port}",
                                    Cookie=cookie)
        assert status == 200 and "The app has quit" in body       # no language cookie: English
        yield


def _no_waitress_threads(timeout=2.0) -> bool:
    """Whether waitress's worker threads have ended (they end a moment after shutdown)."""
    deadline = time.monotonic() + timeout
    while any(t.name.startswith("waitress-") for t in threading.enumerate()):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def _wait_for_port(inst, timeout=5.0) -> int:
    """The port of the app.json a server of `inst` writes once it listens."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return json.loads(inst.app_json.read_text(encoding="utf-8"))["port"]
        except (OSError, ValueError):
            time.sleep(0.02)
    pytest.fail("no app.json")


# --- the port ---------------------------------------------------------------------------------

def test_choose_port_prefers_the_configured_one_when_free():
    port = _free_port()
    assert launcher.choose_port(port) == port


def test_choose_port_falls_back_when_taken():
    with socket.socket() as held:
        held.bind((HOST, 0))
        held.listen()
        taken = held.getsockname()[1]
        port = launcher.choose_port(taken)
        assert port != taken
    with socket.socket() as probe:
        probe.bind((HOST, port))            # the port it gave is free


def test_choose_port_takes_its_port_back_right_after_a_quit():
    # A quitting app closes its connections first, which leaves them in TIME_WAIT on its port
    # for a while. waitress binds with SO_REUSEADDR anyway, so the port counts as free: a quick
    # restart keeps its port (and the user's bookmarks).
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, 0))
        server.listen()
        port = server.getsockname()[1]
        with socket.create_connection((HOST, port)) as client:
            conn, _ = server.accept()
            conn.close()                    # the server's side closes first: TIME_WAIT
            client.recv(1)
    assert launcher.choose_port(port) == port


def test_choose_port_skips_a_port_where_something_answers(monkeypatch):
    # On macOS a bind with SO_REUSEADDR on 127.0.0.1 succeeds beside a program listening on all
    # addresses on that port, so the bind probe alone would call it free; here the probe is made
    # to succeed that way. A program that accepts connections there holds the port.
    real_bound_port = launcher._bound_port
    monkeypatch.setattr(launcher, "_bound_port",
                        lambda port: port if port else real_bound_port(0))
    with socket.socket() as held:
        held.bind((HOST, 0))
        held.listen()
        taken = held.getsockname()[1]
        port = launcher.choose_port(taken)
        assert port != taken and port != 0
    free = _free_port()
    assert launcher.choose_port(free) == free           # nothing answers there


# --- a running instance -----------------------------------------------------------------------

def test_find_running_is_none_without_app_json(tmp_path):
    inst = open_instance(None, home=tmp_path / "inst")
    assert running.find_running(inst, "s3cret") is None


def test_find_running_ignores_stale_app_json(tmp_path):
    inst = open_instance(None, home=tmp_path / "inst")
    _write_app_json(inst, _free_port())     # nothing listens there any more
    started = time.monotonic()
    assert running.find_running(inst, "s3cret", timeout=5.0) is None
    assert time.monotonic() - started < 5.0


@pytest.mark.parametrize("content", [
    b"", b"not json", b"\xff\xfe", b"[47117]", b"{}", b'{"port": "47117"}', b'{"port": true}',
    b'{"port": 0}', b'{"port": 70000}',
])
def test_find_running_ignores_a_broken_app_json(tmp_path, content):
    inst = open_instance(None, home=tmp_path / "inst")
    inst.app_json.write_bytes(content)
    assert running.find_running(inst, "s3cret") is None


def test_find_running_ignores_other_instance(tmp_path, stub):
    inst = open_instance(None, home=tmp_path / "inst")
    _write_app_json(inst, stub.port)
    stub.secret = "s3cret"
    stub.answer.update(app="spine-app", instance="0123456789ab")
    assert running.find_running(inst, "s3cret") is None
    stub.answer.update(app="something-else", instance=inst.instance_id)
    assert running.find_running(inst, "s3cret") is None
    stub.answer.update(app="spine-app")
    assert running.find_running(inst, "s3cret") == stub.port
    inst.app_json.write_text(json.dumps({"port": str(stub.port)}), encoding="utf-8")
    assert running.find_running(inst, "s3cret") is None  # not an app.json the app writes


def test_find_running_needs_the_proof_of_the_secret(tmp_path, stub):
    # The instance id is no secret (anyone can compute it from the folder): a program that took
    # the port after a crash could answer with it. Only the proof for a fresh nonce shows that the
    # server holds the instance's secret, and only then does the launcher hand it the start URL.
    inst = open_instance(None, home=tmp_path / "inst")
    _write_app_json(inst, stub.port)
    stub.answer.update(app="spine-app", instance=inst.instance_id)
    assert running.find_running(inst, "s3cret") is None             # no proof
    stub.secret = "another secret"
    assert running.find_running(inst, "s3cret") is None             # the proof of another one
    for forged in (_proof("s3cret", "0" * 32), "", "schlüssel", 123, None):
        stub.proof = forged                 # a replayed proof, junk, no string
        assert running.find_running(inst, "s3cret") is None
    stub.proof = None
    stub.secret = "s3cret"
    assert running.find_running(inst, "s3cret") == stub.port
    nonces = [n for n in stub.nonces if n is not None]
    assert len(nonces) == len(stub.nonces) == 8
    assert len(set(nonces)) == len(nonces)                           # a fresh one each time
    assert all(len(n) == 32 and set(n) <= set("0123456789abcdef") for n in nonces)


def test_start_url():
    assert running.start_url(47117, "abc_-9") == "http://127.0.0.1:47117/start?key=abc_-9"
    # A secret written by hand stays one query value.
    assert running.start_url(5000, "a&b c#") == "http://127.0.0.1:5000/start?key=a%26b%20c%23"


# --- one start at a time ---------------------------------------------------------------------

def test_wait_for_turn_hands_over_once_the_holder_answers(tmp_path, monkeypatch):
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    calls = []

    def answers_on_the_third_call(instance, secret):
        calls.append(secret)
        return 4711 if len(calls) == 3 else None

    monkeypatch.setattr(running, "find_running", answers_on_the_third_call)
    with try_lock(inst) as held:
        assert held is not None
        assert running.wait_for_turn(inst, timeout=5, interval=0.01) == (None, 4711, secret)
    assert calls == [secret] * 3


def test_wait_for_turn_asks_no_app_before_the_holder_made_the_secret(tmp_path, monkeypatch):
    # The start that holds the lock creates the secret; until then no app of the instance can
    # answer, and a waiting start asks none and creates none.
    inst = open_instance(None, home=tmp_path / "inst")
    path = inst.secrets_dir / "app.secret"
    calls = []

    def answers_once_asked(instance, secret):
        calls.append(secret)
        return 4711

    monkeypatch.setattr(running, "find_running", answers_once_asked)
    with try_lock(inst) as held:
        assert held is not None
        assert running.wait_for_turn(inst, timeout=0.1, interval=0.01) == (None, None, None)
        assert calls == [] and not path.exists()
        secret = load_or_create_secret(inst)            # the holder's, under its lock
        assert running.wait_for_turn(inst, timeout=5, interval=0.01) == (None, 4711, secret)


def test_a_start_beside_an_app_whose_secret_is_gone_says_so_soon(tmp_path, monkeypatch, capsys):
    # Spine shows the output of a companion's start and waits no longer for it than the start waits.
    config = _config(tmp_path)
    inst = open_instance(str(config))
    monkeypatch.setattr(running, "KEY_GRACE", 0.2)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    with try_lock(inst) as held:
        assert held is not None
        began = time.monotonic()
        assert launcher.main(["--config", str(config), "--no-browser"]) == 2
        assert 0.2 <= time.monotonic() - began < 5
    err = capsys.readouterr().err
    assert err.startswith("spine-app: an app of ") and f"{inst.secret_path} is missing" in err
    assert not inst.secret_path.exists()


def test_wait_for_turn_takes_the_lock_once_the_holder_ends(tmp_path, monkeypatch):
    inst = open_instance(None, home=tmp_path / "inst")
    held = try_lock(inst)
    calls = []

    def ends_on_the_second_call(instance, secret):
        calls.append(secret)
        if len(calls) == 2:
            held.release()          # the other start quits: it answers no more and lets go

    load_or_create_secret(inst)
    monkeypatch.setattr(running, "find_running", ends_on_the_second_call)
    lock, port, _ = running.wait_for_turn(inst, timeout=5, interval=0.01)
    try:
        assert port is None and isinstance(lock, InstanceLock)
        assert len(calls) == 2
        assert try_lock(inst) is None           # a real lock: the next start has to wait
    finally:
        lock.release()


def test_main_gives_up_on_a_silent_holder(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path)
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    monkeypatch.setattr(launcher, "START_TIMEOUT", 0.3)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    with try_lock(inst) as held:
        assert held is not None
        started = time.monotonic()
        assert launcher.main(["--config", str(config), "--no-browser"]) == 2
        assert time.monotonic() - started < 5
    captured = capsys.readouterr()
    message = (f"another start of this instance holds {inst.app_lock} and does not answer "
               f"within 0.3 s")
    assert captured.err == f"spine-app: {message}\n"
    assert "app.lock" in captured.err and "does not answer" in captured.err
    log = (inst.logs_dir / "app.log").read_text(encoding="utf-8")
    assert f"ERROR spine_app.running: {message}" in log
    assert secret not in captured.out + captured.err + log


def _updating(inst, step, status="running"):
    inst.updates_dir.mkdir(exist_ok=True)
    (inst.updates_dir / "state.json").write_text(
        json.dumps({"status": status, "step": step}), encoding="utf-8")


@pytest.mark.parametrize("step", ["quit", "backup", "restore"])
def test_main_does_not_start_while_an_update_works_on_the_data(tmp_path, monkeypatch, capsys, step):
    monkeypatch.setattr("spine_app.instance.default_home", lambda: tmp_path / "home")
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    monkeypatch.setattr(launcher, "wait_for_turn", _must_not_serve)     # nor takes the lock
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    monkeypatch.setattr(launcher, "SAVING_WAIT", 0.0)
    inst = open_instance(None)
    _updating(inst, step)
    with _only_one(inst.updates_dir):
        assert launcher.main([]) == 2
    message = ("an update of Dr.Thimble is saving the data or putting them back; Spine opens again "
               "when it is done")
    assert capsys.readouterr().err == f"spine-app: {message}\n"
    assert message in (inst.logs_dir / "app.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("status, step, runs, own", [
    ("running", "install", True, True), ("running", "check", True, True),
    ("running", "reinstall", True, True), ("aborted", "backup", True, True),
    ("running", "backup", False, True),     # the helper died
    ("running", "backup", True, False)])    # of an instance no update is about
def test_main_starts_at_any_other_time_of_an_update(tmp_path, monkeypatch, status, step, runs, own):
    _needs_the_extra()
    monkeypatch.setattr("spine_app.instance.default_home", lambda: tmp_path / "home")
    served = []
    monkeypatch.setattr(launcher, "serve", lambda instance, **kwargs: served.append(instance))
    config = None if own else str(_config(tmp_path))
    inst = open_instance(config)
    _updating(inst, step, status)
    with _only_one(inst.updates_dir) if runs else nullcontext():
        assert launcher.main(["--no-browser", *(["--config", config] if config else [])]) == 0
    assert len(served) == 1


@pytest.mark.parametrize("step", ["backup", "restore"])
def test_main_waits_for_a_helper_that_starts_it_and_ends(tmp_path, monkeypatch, step):
    """It starts Spine just before it ends, and state.json may still tell of the data: the helper
    could not write it, or put back what a helper that died had left."""
    _needs_the_extra()
    monkeypatch.setattr("spine_app.instance.default_home", lambda: tmp_path / "home")
    served = []
    monkeypatch.setattr(launcher, "serve", lambda instance, **kwargs: served.append(instance))
    inst = open_instance(None)
    _updating(inst, step)
    held, ends = threading.Event(), threading.Event()

    def helper():
        with _only_one(inst.updates_dir):
            held.set()
            ends.wait(10)

    thread = threading.Thread(target=helper)
    thread.start()
    assert held.wait(10)
    real, asked = launcher.saving, []

    def saving(instance):
        asked.append(real(instance))
        ends.set()                              # only after the first answer
        return asked[-1]

    monkeypatch.setattr(launcher, "saving", saving)
    try:
        assert launcher.main(["--no-browser"]) == 0
    finally:
        ends.set()
        thread.join()
    assert asked[0] and not asked[-1] and len(served) == 1


@pytest.mark.parametrize("option, code", [("--quit", 0), ("--url", 1), ("--backup-list", 0)])
def test_the_other_commands_do_not_ask_whether_the_data_are_saved(tmp_path, monkeypatch, option,
                                                                  code):
    monkeypatch.setattr("spine_app.instance.default_home", lambda: tmp_path / "home")
    inst = open_instance(None)
    _updating(inst, "backup")
    monkeypatch.setattr(launcher, "saving", _must_not_serve)
    with _only_one(inst.updates_dir):
        assert launcher.main([option]) == code


def test_main_creates_the_secret_only_with_the_lock(tmp_path, monkeypatch):
    # The first start of an instance whose lock another start holds creates no secret: the
    # holder does, once (no two starts write one each).
    config = _config(tmp_path)
    inst = open_instance(str(config))
    monkeypatch.setattr(launcher, "START_TIMEOUT", 0.2)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    with try_lock(inst) as held:
        assert held is not None
        assert launcher.main(["--config", str(config), "--no-browser"]) == 2
    assert not (inst.secrets_dir / "app.secret").exists()
    served = []
    monkeypatch.setattr(launcher, "serve", lambda instance, **kwargs: served.append(kwargs))
    _needs_the_extra()
    assert launcher.main(["--config", str(config), "--no-browser"]) == 0
    assert [kwargs["secret"] for kwargs in served] == [load_or_create_secret(inst)]


def test_simultaneous_starts_make_one_server(tmp_path):
    # A double-click on the shortcut, and one more, on the first start of the instance (no
    # secret yet): three starts at once make one server, the others hand over to it.
    _needs_the_extra()
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    starts = [subprocess.Popen([sys.executable, "-m", "spine_app", "--config", str(config),
                                "--no-browser"], cwd=ROOT, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True) for _ in range(3)]
    try:
        deadline = time.monotonic() + 30
        while sum(p.poll() is not None for p in starts) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        ended = [p for p in starts if p.poll() is not None]
        running = [p for p in starts if p.poll() is None]
        # Counts first, with what the ended ones said: unpacking alone would fail on a bare
        # ValueError that hides why a start ended (or why none did).
        outputs = {start.pid: (start.returncode, *start.communicate()) for start in ended}
        assert (len(ended), len(running)) == (2, 1), outputs
        [server] = running
        port = _wait_for_port(inst)
        assert json.loads(inst.app_json.read_text(encoding="utf-8"))["pid"] == server.pid
        secret = load_or_create_secret(inst)        # the one the starts created
        for start in ended:
            _, out, err = outputs[start.pid]
            assert start.returncode == 0, err
            assert f"spine-app is already running: http://{HOST}:{port}\n" in out
            assert secret not in out + err
        with _quitting(port, secret):
            out, err = server.communicate(timeout=10)
        assert server.returncode == 0, err
        assert f"spine-app: http://{HOST}:{port}\n" in out
        assert secret not in out + err
    finally:
        for start in starts:
            if start.poll() is None:
                start.terminate()
            start.wait(timeout=10)
            start.stdout.close()
            start.stderr.close()


# --- main -------------------------------------------------------------------------------------

def test_main_hands_over_to_running_instance(tmp_path, stub, monkeypatch, capsys):
    config = _config(tmp_path)
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    stub.answer.update(app="spine-app", instance=inst.instance_id)
    stub.secret = secret
    _write_app_json(inst, stub.port)
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)

    assert launcher.main(["--config", str(config)]) == 0
    assert opened == [running.start_url(stub.port, secret)]
    out = capsys.readouterr().out
    assert f"spine-app is already running: http://127.0.0.1:{stub.port}" in out
    assert secret not in out

    assert launcher.main(["--config", str(config), "--no-browser"]) == 0
    assert len(opened) == 1
    assert "spine-app is already running" in capsys.readouterr().out


@pytest.mark.parametrize("proof", [None, "0" * 64], ids=["no proof", "wrong proof"])
def test_main_does_not_hand_over_without_the_proof(tmp_path, stub, monkeypatch, capsys, proof):
    _needs_the_extra()
    config = _config(tmp_path)
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    stub.answer.update(app="spine-app", instance=inst.instance_id)
    stub.proof = proof
    _write_app_json(inst, stub.port)
    opened, served = [], []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    monkeypatch.setattr(launcher, "serve", lambda instance, **kwargs: served.append(kwargs))

    assert launcher.main(["--config", str(config)]) == 0
    assert len(served) == 1                 # it starts its own server
    assert opened == []                     # and never sends the start URL to the stub
    captured = capsys.readouterr()
    assert "already running" not in captured.out
    assert secret not in captured.out + captured.err


def test_main_without_the_extra_says_how_to_install(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path)
    real_import = builtins.__import__

    def without_flask(name, *args, **kwargs):
        if name == "flask" or name.startswith("flask."):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_flask)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    assert launcher.main(["--config", str(config), "--no-browser"]) == 2
    message = "spine-app needs the app extra: pip install 'drthimble-spine[app]'"
    assert message in capsys.readouterr().err
    log = config.parent / "logs" / "app.log"
    assert f"ERROR spine_app.running: {message}" in log.read_text(encoding="utf-8")


def test_main_with_a_missing_config_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    assert launcher.main(["--config", str(tmp_path / "missing.toml")]) == 2
    assert "no spine.toml at" in capsys.readouterr().err


@pytest.mark.parametrize("break_it, message, logged", [
    (lambda inst: (inst.secrets_dir / "app.secret").write_text(" \n", encoding="utf-8"),
     "app.secret is empty", True),
    (lambda inst: (inst.secrets_dir / "app.secret").mkdir(), "app.secret", True),
    (lambda inst: (inst.secrets_dir / "app.secret").write_bytes(b"\xc4\xff\n"),
     "app.secret is not UTF-8 text", True),
    (lambda inst: (inst.logs_dir / "app.log").mkdir(), "app.log", False),
    (lambda inst: inst.app_lock.mkdir(), "app.lock", True),
], ids=["empty secret", "secret is a folder", "secret not UTF-8", "log is a folder",
        "lock is a folder"])
def test_main_refuses_an_unusable_instance(tmp_path, monkeypatch, capsys, break_it, message,
                                           logged):
    config = _config(tmp_path)
    inst = open_instance(str(config))
    break_it(inst)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    assert launcher.main(["--config", str(config), "--no-browser"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("spine-app: ") and message in err and "Traceback" not in err
    # Once the log is set up (the secret is read after it), the message goes there as well.
    log = inst.logs_dir / "app.log"
    if logged:
        assert f"ERROR spine_app.running: {err.removeprefix('spine-app: ').strip()}" in (
            log.read_text(encoding="utf-8"))
    elif log.is_file():
        assert message not in log.read_text(encoding="utf-8")


@pytest.mark.parametrize("content, message", [
    (b"[app]\nport = 80\n", "[app] port must be an integer from 1024 to 65535"),
    (b'db = "\xc4.db"\n', "spine.toml is not UTF-8 text"),
    (b"[app\nport = 8123\n", "spine.toml: "),
], ids=["bad [app]", "config not UTF-8", "config not TOML"])
def test_main_starts_despite_a_broken_config(tmp_path, monkeypatch, capsys, content, message):
    # A broken spine.toml no longer stops the start: the app says so on stderr and in the log,
    # serves on the default port and shows the problem on its pages.
    _needs_the_extra()
    config = _config(tmp_path)
    config.write_bytes(content)
    inst = open_instance(str(config))
    served = []
    monkeypatch.setattr(launcher, "serve", lambda instance, **kwargs: served.append(kwargs))
    monkeypatch.setattr(launcher, "choose_port", lambda preferred: preferred)
    assert launcher.main(["--config", str(config), "--no-browser"]) == 0
    assert [kwargs["port"] for kwargs in served] == [47117]
    err = capsys.readouterr().err
    assert err.startswith("spine-app: ") and message in err and "Traceback" not in err
    line = err.strip().removeprefix("spine-app: ")
    assert f"WARNING spine_app.launcher: {line}" in (
        inst.logs_dir / "app.log").read_text(encoding="utf-8")


def test_main_reports_a_server_that_cannot_start(tmp_path, monkeypatch, capsys):
    _needs_the_extra()
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    used = []

    def taken_meanwhile(instance, *, port, secret, on_ready):
        used.append(port)       # another program bound the port between the probe and the bind
        raise OSError(errno.EADDRINUSE, os.strerror(errno.EADDRINUSE))

    monkeypatch.setattr(launcher, "serve", taken_meanwhile)
    assert launcher.main(["--config", str(config), "--no-browser"]) == 2
    message = f"cannot serve on 127.0.0.1:{used[0]}: {os.strerror(errno.EADDRINUSE)}"
    captured = capsys.readouterr()
    assert captured.err == f"spine-app: {message}\n"
    log = (inst.logs_dir / "app.log").read_text(encoding="utf-8")
    assert f"ERROR spine_app.running: {message}" in log
    assert secret not in captured.out + captured.err + log


def test_main_reports_an_app_json_it_cannot_write(tmp_path, monkeypatch, capsys):
    # The real server: it listens, then fails to write app.json (here a folder). main ends with
    # a message, and the server leaves no thread of waitress behind.
    _needs_the_extra()
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    inst.app_json.mkdir()
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    assert launcher.main(["--config", str(config), "--no-browser"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("spine-app: cannot serve on 127.0.0.1:") and "app.json" in err
    assert "Traceback" not in err
    assert _no_waitress_threads()
    assert inst.app_json.is_dir()


def test_main_serves_on_another_port_when_taken_and_opens_the_browser(tmp_path, monkeypatch,
                                                                      capsys):
    _needs_the_extra()
    served = []

    def fake_serve(instance, *, port, secret, on_ready):
        served.append((instance, port, secret))
        on_ready(port)

    opened = []
    monkeypatch.setattr(launcher, "serve", fake_serve)
    monkeypatch.setattr(webbrowser, "open", opened.append)
    with socket.socket() as held:
        held.bind((HOST, 0))
        held.listen()
        taken = held.getsockname()[1]
        config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {taken}\n")
        inst = open_instance(str(config))
        secret = load_or_create_secret(inst)
        assert launcher.main(["--config", str(config)]) == 0

    [(instance, port, given)] = served
    assert instance.home == inst.home and port != taken and given == secret
    assert opened == [running.start_url(port, secret)]
    out = capsys.readouterr().out
    log = (inst.logs_dir / "app.log").read_text(encoding="utf-8")
    for text in (out, log):
        assert f"port {taken} is taken; using {port}" in text
        assert f"http://127.0.0.1:{port}" in text
        assert secret not in text
    assert f"spine-app: http://127.0.0.1:{port}\n" in out


# --- spine-app --quit -------------------------------------------------------------------------

@pytest.mark.parametrize("with_config", [False, True], ids=["default folder", "--config"])
def test_quit_without_an_instance_creates_nothing(tmp_path, monkeypatch, capsys, with_config):
    home = tmp_path / "user" / "spine"
    monkeypatch.setattr("spine_app.instance.default_home", lambda: home)
    monkeypatch.setattr(running, "find_running", lambda *a, **k: pytest.fail("asked /health"))
    argv = ["--quit"]
    if with_config:
        config = _config(tmp_path)
        argv += ["--config", str(config)]
    assert launcher.main(argv) == 0
    assert capsys.readouterr() == ("spine-app is not running\n", "")
    assert not home.exists() and not (tmp_path / "user").exists()
    if with_config:
        assert sorted(p.name for p in config.parent.iterdir()) == ["spine.toml"]


def test_quit_when_the_app_has_ended(tmp_path, monkeypatch, capsys):
    # A former app left its secret, its app.lock and an app.json behind: the free lock says
    # that no app of the instance runs, and nothing is asked.
    config = _config(tmp_path)
    inst = open_instance(str(config))
    load_or_create_secret(inst)
    try_lock(inst).release()
    _write_app_json(inst, _free_port())
    monkeypatch.setattr(running, "find_running", lambda *a, **k: pytest.fail("asked /health"))
    assert launcher.main(["--quit", "--config", str(config)]) == 0
    assert capsys.readouterr() == ("spine-app is not running\n", "")


def test_a_missing_key_is_not_taken_for_an_app_that_does_not_run(tmp_path, monkeypatch, capsys):
    # An installer would else replace the files of the running app.
    monkeypatch.setattr(launcher, "QUIT_TIMEOUT", 0.1)
    config = _config(tmp_path)
    inst = open_instance(str(config))
    load_or_create_secret(inst)
    with try_lock(inst):                    # as a running app holds it
        inst.secret_path.unlink()
        for option in ("--quit", "--url"):
            assert launcher.main([option, "--config", str(config)]) == 2
            out, err = capsys.readouterr()
            assert out == "" and str(inst.secret_path) in err and err.startswith("spine-app: ")
    assert launcher.main(["--quit", "--config", str(config)]) == 0
    assert launcher.main(["--url", "--config", str(config)]) == 1
    assert not inst.secret_path.exists()


def test_quit_waits_longer_than_a_running_job_may_take_to_stop(tmp_path, monkeypatch, capsys):
    # serve releases the lock only once the Runner has shut down: a cancelled child gets
    # STOP_GRACE before the kill, and the worker up to STOP_GRACE + 5 s. --quit must not report
    # "did not stop" (rc 2, and the installer aborts) just before the app stops.
    from spine_app import actions
    assert launcher.QUIT_TIMEOUT == actions.STOP_GRACE + 10.0 == 20.0
    config = _config(tmp_path)
    inst = open_instance(str(config))
    load_or_create_secret(inst)
    try_lock(inst).release()
    timeouts = []

    def stop_running(instance, secret, *, timeout):
        timeouts.append(timeout)
        return "timeout"

    monkeypatch.setattr(running, "stop_running", stop_running)
    assert launcher.main(["--quit", "--config", str(config)]) == 2
    assert timeouts == [20.0]
    assert capsys.readouterr().err == (f"spine-app: the app of {inst.home} did not stop "
                                       f"within 20 s\n")


def test_quit_and_no_browser_exclude_each_other(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    with pytest.raises(SystemExit) as exited:
        launcher.main(["--quit", "--no-browser", "--config", str(_config(tmp_path))])
    assert exited.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_quit_stops_a_running_app(tmp_path, capsys):
    _needs_the_extra()
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    app = subprocess.Popen([sys.executable, "-m", "spine_app", "--config", str(config),
                            "--no-browser"], cwd=ROOT, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True)
    try:
        port = _wait_for_port(inst, timeout=15)
        secret = load_or_create_secret(inst)        # the one the app created
        assert launcher.main(["--quit", "--config", str(config)]) == 0
        captured = capsys.readouterr()
        assert captured == ("spine-app stopped\n", "")
        out, err = app.communicate(timeout=5)
        assert app.returncode == 0, err
        assert f"spine-app: http://{HOST}:{port}\n" in out
        assert not inst.app_json.exists()
        log = (inst.logs_dir / "app.log").read_text(encoding="utf-8")
        assert "INFO spine_app.launcher: stopped" in log
        assert "Traceback" not in log + err
        assert secret not in captured.out + captured.err + out + err + log
    finally:
        if app.poll() is None:
            app.kill()
        app.wait(timeout=10)
        app.stdout.close()
        app.stderr.close()


# --- spine-app --url --------------------------------------------------------------------------

def test_url_prints_the_start_url_of_the_running_app(tmp_path, monkeypatch, capsys, stub):
    config = _config(tmp_path)
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    try_lock(inst).release()                # a running app has created its app.lock
    stub.answer = {"app": "spine-app", "instance": inst.instance_id}
    stub.secret = secret
    _write_app_json(inst, stub.port)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    assert launcher.main(["--url", "--config", str(config)]) == 0
    assert capsys.readouterr() == (running.start_url(stub.port, secret) + "\n", "")
    assert len(stub.nonces) == 1                     # the proof of the secret was asked for
    assert not (inst.logs_dir / "app.log").exists()  # the URL carries the key: nothing logs it


@pytest.mark.parametrize("with_config", [False, True], ids=["default folder", "--config"])
def test_url_without_an_instance_creates_nothing(tmp_path, monkeypatch, capsys, with_config):
    home = tmp_path / "user" / "spine"
    monkeypatch.setattr("spine_app.instance.default_home", lambda: home)
    monkeypatch.setattr(running, "find_running", lambda *a, **k: pytest.fail("asked /health"))
    argv = ["--url"]
    if with_config:
        config = _config(tmp_path)
        argv += ["--config", str(config)]
    assert launcher.main(argv) == 1
    assert capsys.readouterr() == ("", "spine-app is not running\n")
    assert not home.exists() and not (tmp_path / "user").exists()
    if with_config:
        assert sorted(p.name for p in config.parent.iterdir()) == ["spine.toml"]


def test_url_when_the_app_has_ended(tmp_path, capsys):
    # A former app left its secret, its app.lock and an app.json behind; nothing answers there.
    config = _config(tmp_path)
    inst = open_instance(str(config))
    load_or_create_secret(inst)
    try_lock(inst).release()
    _write_app_json(inst, _free_port())
    assert launcher.main(["--url", "--config", str(config)]) == 1
    assert capsys.readouterr() == ("", "spine-app is not running\n")


def test_url_of_a_config_that_is_no_file(tmp_path, capsys):
    assert launcher.main(["--url", "--config", str(tmp_path / "missing.toml")]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.startswith("spine-app: ")


@pytest.mark.parametrize("other", ["--quit", "--no-browser"])
def test_url_excludes_quit_and_no_browser(tmp_path, monkeypatch, capsys, other):
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    with pytest.raises(SystemExit) as exited:
        launcher.main(["--url", other, "--config", str(_config(tmp_path))])
    assert exited.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def _forbid_signals(monkeypatch):
    """Fail a test whose code signals a process (the app runs in this process here: a signal
    would hit the tests); os.kill(pid, 0), which only asks whether a pid lives, still works."""
    kill = os.kill

    def no_signal(pid, sig):
        if sig != 0:
            pytest.fail("sent a signal")
        kill(pid, sig)

    monkeypatch.setattr(os, "kill", no_signal)


def _serving_main(tmp_path, monkeypatch):
    """main serving an instance in a thread, as a start does: it holds the instance's lock. The
    instance, its secret, the thread, the list for main's exit code and the port."""
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    thread, outcome = _in_thread(launcher.main, ["--config", str(config), "--no-browser"])
    port = _wait_for_port(inst)
    return inst, secret, thread, outcome, port


def test_quit_stops_a_running_app_over_http(tmp_path, monkeypatch):
    _needs_the_extra()
    _forbid_signals(monkeypatch)
    inst, secret, thread, outcome, port = _serving_main(tmp_path, monkeypatch)
    assert running.stop_running(inst, secret, timeout=10, interval=0.05) == "stopped"
    thread.join(timeout=5)
    assert not thread.is_alive() and outcome == [0]
    assert not inst.app_json.exists()
    with try_lock(inst) as lock:
        assert lock is not None
    assert _no_waitress_threads()


@pytest.mark.skipif(sys.platform == "win32", reason="the fake's wait and SIGTERM are POSIX here")
def test_quit_cancels_a_running_job(tmp_path, monkeypatch):
    # --quit is "Cancel the run and quit": the job is cancelled with its child, then the app
    # quits.
    _needs_the_extra()
    from spine_app.actions import Runner

    _forbid_signals(monkeypatch)
    runners = []

    def fake_runner(config_path, logs_dir):
        runner = Runner(config_path, logs_dir, command=(sys.executable, str(FAKE)))
        runners.append(runner)
        return runner

    monkeypatch.setattr(launcher, "Runner", fake_runner)
    inst, secret, thread, outcome, port = _serving_main(tmp_path, monkeypatch)
    (inst.home / "fake.json").write_text(json.dumps([{"wait_for": "go"}]), encoding="utf-8")
    job = runners[0].start("t", lambda job: None if job.steps else ["run"])
    wait_until(lambda: "waiting" in job.tail(100), timeout=20)
    pid = int(next(line[4:] for line in job.tail(100) if line.startswith("pid ")))
    assert running.stop_running(inst, secret, timeout=20, interval=0.05) == "stopped"
    thread.join(timeout=5)
    assert not thread.is_alive() and outcome == [0]
    assert job.wait(0) and job.state == "cancelled"
    assert not alive(pid)


def test_quit_sends_nothing_without_the_proof(tmp_path, monkeypatch):
    # A start holds the lock but does not answer yet, or a crash left an app.json behind: on its
    # port no app of the instance answers, so nothing is sent there, also not the secret.
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    _write_app_json(inst, _free_port(), pid=os.getpid())
    assert running.find_running(inst, secret) is None
    monkeypatch.setattr(running, "_request_quit", lambda *a: pytest.fail("asked to quit"))
    with try_lock(inst) as held:
        assert held is not None
        assert running.stop_running(inst, secret, timeout=0.3, interval=0.01) == "timeout"


def test_request_quit_leaves_a_failure_to_the_rounds_of_try_lock():
    # The app may end between the proof and the request: nothing listens on its port any more.
    running._request_quit(_free_port(), "s3cret")


# --- the server -------------------------------------------------------------------------------

def _warnings(caplog) -> list[str]:
    """The warnings and errors logged, but for waitress's "Task queue depth is 1": it says so
    whenever a request finds every thread still starting, as on a busy machine."""
    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and r.name != "waitress.queue"]


def test_serve_answers_and_quits(tmp_path, caplog):
    _needs_the_extra()
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    assert isinstance(port, int) and port != 0
    _check_running(inst, port, secret)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    assert not inst.app_json.exists()
    assert _no_waitress_threads()
    assert _warnings(caplog) == []


@pytest.mark.parametrize("message", [None, "cannot set up the home wiki: x", "author"])
def test_serve_sets_up_the_home_wiki_before_it_is_ready(tmp_path, monkeypatch, caplog, message):
    # The home wiki is set up before the app answers; a message goes into the log, and the app
    # starts all the same. Waiting for an author ("author": AUTHOR_MISSING) is no warning.
    _needs_the_extra()
    from spine_app import home_wiki
    waits = message == "author"
    if waits:
        message = home_wiki.AUTHOR_MISSING
        caplog.set_level(logging.INFO, logger=launcher.__name__)

    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    calls, ready = [], queue.Queue()

    def ensure(config_path, **kwargs):
        calls.append((config_path, ready.empty()))
        return message

    monkeypatch.setattr(home_wiki, "ensure_home_wiki", ensure)
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    assert calls == [(inst.config_path, True)]
    _check_running(inst, port, secret)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    warnings = _warnings(caplog)
    assert warnings == ([] if message is None or waits else [message])
    if waits:
        assert str(message) in [r.getMessage() for r in caplog.records
                                if r.levelno == logging.INFO]


def test_serve_removes_the_copies_of_the_ssot_an_earlier_app_left(tmp_path):
    # A download cut off, an upload never confirmed: both hold chats deleted since.
    _needs_the_extra()
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    for stale in (inst.backup_dir / "0123abcd.db", inst.restore_dir / "upload.db"):
        stale.parent.mkdir()
        stale.write_bytes(b"SQLite format 3\x00")
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    assert not inst.backup_dir.exists() and not inst.restore_dir.exists()
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]


def test_serve_removes_a_download_cut_off_and_stops_the_update_at_its_end(tmp_path, monkeypatch):
    _needs_the_extra()
    from spine_app.update_prepare import Update
    stopped = []
    monkeypatch.setattr(Update, "stop", lambda self: stopped.append(self), raising=False)
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    (inst.updates_dir / "new").mkdir(parents=True)
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    assert not (inst.updates_dir / "new").exists() and stopped == []
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    assert stopped


def _thalamus_on(tmp_path):
    """An instance whose [app] switches Thalamus on, and its secret."""
    inst = open_instance(None, home=tmp_path / "inst")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("[app]\nthalamus = true\n")
    return inst, load_or_create_secret(inst)


def test_serve_starts_thalamus_when_switched_on(tmp_path, monkeypatch):
    # Switched on, the start of the app starts Thalamus in a thread of its own: the app answers
    # while Thalamus is still starting.
    _needs_the_extra()
    inst, secret = _thalamus_on(tmp_path)
    exe = tmp_path / "bin" / "thalamus"
    calls, release, ready = queue.Queue(), threading.Event(), queue.Queue()

    def ensure(*args):
        release.wait(10)
        calls.put(args)
        return "http://127.0.0.1:47300/start"

    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: exe)
    monkeypatch.setattr(THALAMUS, "start", ensure)
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    _check_running(inst, port, secret)
    assert calls.empty()                                    # still starting
    release.set()
    assert calls.get(timeout=5) == (exe, inst.config_path, inst.logs_dir)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]


def test_serve_leaves_thalamus_alone_when_switched_off(tmp_path, monkeypatch):
    _needs_the_extra()
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    monkeypatch.setattr(THALAMUS, "find",
                        lambda argv0=None: pytest.fail("looked for Thalamus"))
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]


@pytest.mark.parametrize("exe, error, logged", [
    (Path("thalamus"), CompanionError("fake thalamus: cannot start"),
     "cannot start Thalamus: fake thalamus: cannot start"),
    (None, None, ("Thalamus is switched on but not installed; "
                  "reinstall Spine with Dr.Thimble"))],
    ids=["start_fails", "not_installed"])
def test_serve_starts_when_thalamus_fails(tmp_path, monkeypatch, caplog, exe, error, logged):
    # A start that fails, or no Thalamus at all, stops nothing: it goes into the log.
    _needs_the_extra()
    inst, secret = _thalamus_on(tmp_path)

    def ensure(*args):
        raise error

    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: exe)
    monkeypatch.setattr(THALAMUS, "start", ensure)
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    _check_running(inst, port, secret)
    wait_until(lambda: _warnings(caplog), timeout=5)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    assert _warnings(caplog) == [logged]


def test_serve_starts_every_companion_switched_on(tmp_path, monkeypatch, caplog):
    # One that is not installed keeps no other from starting.
    _needs_the_extra()
    inst, secret = _thalamus_on(tmp_path)
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("colliculus = true\n")
    calls, ready = queue.Queue(), queue.Queue()
    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: None)
    monkeypatch.setattr(COLLICULUS, "find", lambda argv0=None: Path("colli"))
    monkeypatch.setattr(COLLICULUS, "start", lambda *args: calls.put(args))
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    assert calls.get(timeout=5) == (Path("colli"), inst.config_path, inst.logs_dir)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    assert _warnings(caplog) == [
        "Thalamus is switched on but not installed; reinstall Spine with Dr.Thimble"]


def test_quitting_spine_leaves_thalamus_running(tmp_path, monkeypatch, fake_thalamus):
    # Agents use Thalamus with the app closed as well: `spine-app --quit` ends the app only.
    _needs_the_extra()
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: fake_thalamus)
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\nthalamus = true\n")
    inst = open_instance(str(config))
    thread, outcome = _in_thread(launcher.main, ["--config", str(config), "--no-browser"])
    _wait_for_port(inst)
    wait_until(lambda: THALAMUS.running_url(fake_thalamus) is not None)
    url = THALAMUS.running_url(fake_thalamus)
    assert launcher.main(["--config", str(config), "--quit"]) == 0
    thread.join(timeout=5)
    assert not thread.is_alive() and outcome == [0]
    assert THALAMUS.running_url(fake_thalamus) == url


def test_serve_starts_when_setting_up_the_home_wiki_raises(tmp_path, monkeypatch, caplog):
    # An error the set-up did not foresee goes into the log with its traceback; the app starts.
    _needs_the_extra()
    from spine_app import home_wiki

    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    ready = queue.Queue()

    def ensure(config_path, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(home_wiki, "ensure_home_wiki", ensure)
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    _check_running(inst, port, secret)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.exc_info[1].args for r in errors] == [("boom",)]


def test_serve_keeps_an_app_json_of_another_process(tmp_path):
    _needs_the_extra()
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    _write_app_json(inst, port, pid=os.getpid() + 1)         # as if a second start had written
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    assert json.loads(inst.app_json.read_text(encoding="utf-8"))["pid"] == os.getpid() + 1


@pytest.mark.skipif(sys.platform == "win32", reason="the fake's wait and SIGTERM are POSIX here")
def test_serve_shuts_the_runner_down_after_ctrl_c(tmp_path, monkeypatch):
    # Ctrl-C ends server.run with a KeyboardInterrupt: the running job is cancelled with its
    # child, as at a quit, and serve leaves no thread of waitress behind.
    _needs_the_extra()
    import waitress.server
    from spine_app.actions import Runner

    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    (inst.home / "fake.json").write_text(json.dumps([{"wait_for": "go"}]), encoding="utf-8")
    runners, jobs = [], []

    def fake_runner(config_path, logs_dir):
        runner = Runner(config_path, logs_dir, command=(sys.executable, str(FAKE)))
        runners.append(runner)
        return runner

    def interrupted(server):
        job = runners[0].start("t", lambda job: None if job.steps else ["run"])
        jobs.append(job)
        deadline = time.monotonic() + 20
        while "waiting" not in job.tail(100) and time.monotonic() < deadline:
            time.sleep(0.01)
        raise KeyboardInterrupt

    monkeypatch.setattr(launcher, "Runner", fake_runner)
    monkeypatch.setattr(waitress.server.BaseWSGIServer, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        launcher.serve(inst, port=0, secret=secret, on_ready=lambda port: None)
    [job] = jobs
    assert "waiting" in job.tail(100)
    pid = int(next(line[4:] for line in job.tail(100) if line.startswith("pid ")))
    assert job.wait(0) and job.state == "cancelled"     # shut down within serve
    assert not alive(pid)
    assert not inst.app_json.exists()
    assert _no_waitress_threads()


class _HandlerBeforeServe(SystemExit):
    """Raised by the stand-in for the handler that was in place before serve: it must not run.
    (A SystemExit ends waitress's loop, so serve ends also when it does.)"""


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM and SIGHUP end a process there")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_serve_shuts_the_runner_down_on_sigterm_and_sighup(tmp_path, monkeypatch, name):
    # kill, a closed terminal or logging out end the app as a quit does: the running job is
    # cancelled with its child, app.json is removed, no thread of waitress stays, and the
    # handlers in place before serve are back.
    _needs_the_extra()
    from spine_app.actions import Runner

    signum = getattr(signal, name)
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    (inst.home / "fake.json").write_text(json.dumps([{"wait_for": "go"}]), encoding="utf-8")
    runners, jobs, before_calls = [], [], []

    def fake_runner(config_path, logs_dir):
        runner = Runner(config_path, logs_dir, command=(sys.executable, str(FAKE)))
        runners.append(runner)
        return runner

    def before(signum, frame):
        before_calls.append(signum)
        raise _HandlerBeforeServe

    def on_ready(port):
        def start_and_signal():
            job = runners[0].start("t", lambda job: None if job.steps else ["run"])
            jobs.append(job)
            deadline = time.monotonic() + 20
            while "waiting" not in job.tail(100) and time.monotonic() < deadline:
                time.sleep(0.01)
            signal.pthread_kill(threading.main_thread().ident, signum)

        threading.Thread(target=start_and_signal, daemon=True).start()

    monkeypatch.setattr(launcher, "Runner", fake_runner)
    previous = signal.signal(signum, before)
    try:
        launcher.serve(inst, port=0, secret=secret, on_ready=on_ready)
        assert signal.getsignal(signum) is before
    finally:
        signal.signal(signum, previous)
    assert before_calls == []
    [job] = jobs
    assert "waiting" in job.tail(100)
    pid = int(next(line[4:] for line in job.tail(100) if line.startswith("pid ")))
    assert job.wait(0) and job.state == "cancelled"     # shut down within serve
    assert not alive(pid)
    assert not inst.app_json.exists()
    assert _no_waitress_threads()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM and SIGHUP end a process there")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_an_ignored_signal_stays_ignored(name):
    # Under `nohup spine-app &` SIGHUP is ignored: closing the terminal must not stop the app.
    signum = getattr(signal, name)
    previous = signal.signal(signum, signal.SIG_IGN)
    replaced = {}
    try:
        replaced = launcher._stop_on_signals(lambda: None)
        assert signal.getsignal(signum) is signal.SIG_IGN
        assert signum not in replaced
    finally:
        for other, handler in replaced.items():     # the other signal got the app's handler
            signal.signal(other, signal.SIG_DFL if handler is None else handler)
        signal.signal(signum, previous)


def test_secret_not_in_log(tmp_path, monkeypatch, capsys):
    _needs_the_extra()
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    thread, outcome = _in_thread(launcher.main, ["--config", str(config), "--no-browser"])
    port = _wait_for_port(inst)
    _check_running(inst, port, secret)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [0]
    assert not inst.app_json.exists()
    log = (inst.logs_dir / "app.log").read_text(encoding="utf-8")
    assert f"http://127.0.0.1:{port}" in log
    assert secret not in log
    assert "Traceback" not in log and "Bad file descriptor" not in log
    captured = capsys.readouterr()
    assert f"spine-app: http://127.0.0.1:{port}\n" in captured.out
    assert secret not in captured.out + captured.err


def test_python_m_spine_app_is_the_launcher():
    out = subprocess.run([sys.executable, "-m", "spine_app", "--help"], cwd=ROOT,
                         capture_output=True, check=False, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("usage: spine-app") and "--no-browser" in out.stdout
