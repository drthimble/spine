"""spine_app.launcher: the port, a running instance, the browser, the server and quitting. The
tests of the port, of a running instance and of main's refusals run without the app extra; the
ones that start the server, or get past main's check of the extra, skip without it."""
import builtins
import http.client
import http.server
import json
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from spine_app import launcher
from spine_app.instance import MINIMAL_CONFIG, load_or_create_secret, open_instance

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"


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


@pytest.fixture
def stub():
    """A small HTTP server in a thread whose GET /health answers with `stub.answer` (JSON), like
    a running app; `stub.port` is its port."""
    answer = {}

    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(answer).encode()
            self.send_response(200 if self.path == "/health" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer((HOST, 0), Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(port=server.server_address[1], answer=answer)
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
        except BaseException as exc:     # noqa: BLE001 - reported by the test, not swallowed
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


def _check_running(inst, port):
    status, _, body = _request(port, "GET", "/health")
    assert status == 200
    assert json.loads(body) == {"app": "spine-app", "instance": inst.instance_id}
    assert (json.loads(inst.app_json.read_text(encoding="utf-8"))
            == {"port": port, "pid": os.getpid(), "instance": inst.instance_id})
    assert launcher.find_running(inst) == port          # a second start would hand over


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
        assert status == 200 and "beendet" in body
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


# --- a running instance -----------------------------------------------------------------------

def test_find_running_is_none_without_app_json(tmp_path):
    inst = open_instance(None, home=tmp_path / "inst")
    assert launcher.find_running(inst) is None


def test_find_running_ignores_stale_app_json(tmp_path):
    inst = open_instance(None, home=tmp_path / "inst")
    _write_app_json(inst, _free_port())     # nothing listens there any more
    started = time.monotonic()
    assert launcher.find_running(inst, timeout=1.0) is None
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize("content", [
    b"", b"not json", b"\xff\xfe", b"[47117]", b"{}", b'{"port": "47117"}', b'{"port": true}',
    b'{"port": 0}', b'{"port": 70000}',
])
def test_find_running_ignores_a_broken_app_json(tmp_path, content):
    inst = open_instance(None, home=tmp_path / "inst")
    inst.app_json.write_bytes(content)
    assert launcher.find_running(inst) is None


def test_find_running_ignores_other_instance(tmp_path, stub):
    inst = open_instance(None, home=tmp_path / "inst")
    _write_app_json(inst, stub.port)
    stub.answer.update(app="spine-app", instance="0123456789ab")
    assert launcher.find_running(inst) is None
    stub.answer.update(app="something-else", instance=inst.instance_id)
    assert launcher.find_running(inst) is None
    stub.answer.update(app="spine-app")
    assert launcher.find_running(inst) == stub.port
    inst.app_json.write_text(json.dumps({"port": str(stub.port)}), encoding="utf-8")
    assert launcher.find_running(inst) is None          # not an app.json the app writes


def test_start_url():
    assert launcher.start_url(47117, "abc_-9") == "http://127.0.0.1:47117/start?key=abc_-9"
    # A secret written by hand stays one query value.
    assert launcher.start_url(5000, "a&b c#") == "http://127.0.0.1:5000/start?key=a%26b%20c%23"


# --- main -------------------------------------------------------------------------------------

def test_main_hands_over_to_running_instance(tmp_path, stub, monkeypatch, capsys):
    config = _config(tmp_path)
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    stub.answer.update(app="spine-app", instance=inst.instance_id)
    _write_app_json(inst, stub.port)
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    monkeypatch.setattr(launcher, "serve", _must_not_serve)

    assert launcher.main(["--config", str(config)]) == 0
    assert opened == [launcher.start_url(stub.port, secret)]
    out = capsys.readouterr().out
    assert f"spine-app is already running: http://127.0.0.1:{stub.port}" in out
    assert secret not in out

    assert launcher.main(["--config", str(config), "--no-browser"]) == 0
    assert len(opened) == 1
    assert "spine-app is already running" in capsys.readouterr().out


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
    assert "spine-app needs the app extra: pip install 'spine[app]'" in capsys.readouterr().err


def test_main_with_a_missing_config_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    assert launcher.main(["--config", str(tmp_path / "missing.toml")]) == 2
    assert "no spine.toml at" in capsys.readouterr().err


@pytest.mark.parametrize("break_it, message", [
    (lambda inst: (inst.secrets_dir / "app.secret").write_text(" \n", encoding="utf-8"),
     "app.secret is empty"),
    (lambda inst: (inst.secrets_dir / "app.secret").mkdir(), "app.secret"),
    (lambda inst: inst.config_path.write_text("[app]\nport = 80\n", encoding="utf-8"),
     "[app] port must be an integer from 1024 to 65535"),
    (lambda inst: (inst.logs_dir / "app.log").mkdir(), "app.log"),
], ids=["empty secret", "secret is a folder", "bad [app]", "log is a folder"])
def test_main_refuses_an_unusable_instance(tmp_path, monkeypatch, capsys, break_it, message):
    config = _config(tmp_path)
    break_it(open_instance(str(config)))
    monkeypatch.setattr(launcher, "serve", _must_not_serve)
    assert launcher.main(["--config", str(config), "--no-browser"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("spine-app: ") and message in err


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
    assert opened == [launcher.start_url(port, secret)]
    out = capsys.readouterr().out
    log = (inst.logs_dir / "app.log").read_text(encoding="utf-8")
    for text in (out, log):
        assert f"port {taken} is taken; using {port}" in text
        assert f"http://127.0.0.1:{port}" in text
        assert secret not in text
    assert f"spine-app: http://127.0.0.1:{port}\n" in out


# --- the server -------------------------------------------------------------------------------

def test_serve_answers_and_quits(tmp_path, caplog):
    _needs_the_extra()
    inst = open_instance(None, home=tmp_path / "inst")
    secret = load_or_create_secret(inst)
    ready = queue.Queue()
    thread, outcome = _in_thread(launcher.serve, inst, port=0, secret=secret,
                                 on_ready=ready.put)
    port = ready.get(timeout=5)
    assert isinstance(port, int) and port != 0
    _check_running(inst, port)
    with _quitting(port, secret):
        thread.join(timeout=5)
        assert not thread.is_alive() and outcome == [None]
    assert not inst.app_json.exists()
    assert _no_waitress_threads()
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == []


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


def test_secret_not_in_log(tmp_path, monkeypatch, capsys):
    _needs_the_extra()
    monkeypatch.setattr(webbrowser, "open", _no_browser)
    config = _config(tmp_path, MINIMAL_CONFIG + f"[app]\nport = {_free_port()}\n")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    thread, outcome = _in_thread(launcher.main, ["--config", str(config), "--no-browser"])
    port = _wait_for_port(inst)
    _check_running(inst, port)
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
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("usage: spine-app") and "--no-browser" in out.stdout
