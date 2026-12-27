"""The start of the app (spine-app): it opens the instance, hands over to an app of the same
instance that already runs (or waits for its turn while another start of the instance comes up
or goes down), or takes the instance's lock, picks a port, serves the app with waitress on
127.0.0.1 and opens the browser on the start URL; the app runs until its page "Quit" or
`spine-app --quit` (which asks it over HTTP, as the page does) quits it, or until the end of the
session sends it SIGTERM or SIGHUP. `spine-app --url` prints the start URL of the running app (for
Thalamus' link to Spine).

The module imports without the app extra (the entry point must resolve, and handing over needs
no Flask): Flask and waitress are imported within main and serve only."""
# Counterpart: Thalamus' src/thalamus/app/launcher.py.
# The same pattern, adapted to each side: a change to what both share goes to both.
from __future__ import annotations

import argparse
import hmac
import http.client
import json
import logging
import os
import secrets
import signal
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from http.cookies import CookieError, SimpleCookie
from logging.handlers import RotatingFileHandler
from urllib.parse import quote

from spine.errtext import os_reason
from spine_app.actions import STOP_GRACE, Runner
from spine_app.app_table import read_app_settings
from spine_app.companions import switched_on
from spine_app.instance import (Instance, InstanceError, InstanceLock, health_proof,
                                load_or_create_secret, locate_instance, open_instance,
                                read_secret, remove_ssot_copies, try_lock)

HOST = "127.0.0.1"          # the only address the app listens on; there is no option for another
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3
START_TIMEOUT = 20.0        # seconds a start waits for another start of the instance to settle
# Seconds --quit waits for the app of the instance to stop. The app releases its lock only once
# its Runner has shut down, which takes up to STOP_GRACE + 5 s (a cancelled child gets
# STOP_GRACE before the kill); derived from it, so that the two cannot drift apart. A running
# restore is waited for until it is done (Runner.shutdown): it takes seconds.
QUIT_TIMEOUT = STOP_GRACE + 10.0

log = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """spine-app [--config PATH] [--no-browser | --quit | --url]. Exit code 0 once the app has quit or
    after handing over to a running one; 2 when the instance cannot be opened (the message on
    stderr names the path, never the secret), another start of the instance holds its lock and
    does not answer within START_TIMEOUT, the app extra is missing, or the server cannot start (its
    port was taken meanwhile, app.json cannot be written). Once the log is set up, a message of
    exit code 2 goes there as well. A spine.toml the app cannot use (no UTF-8, no TOML, a bad
    [app]) stops nothing: its error goes to stderr and the log, and the app starts with the
    default settings and shows the error on its pages. The lock is held from before the secret is
    created (on the first start; later ones read it) and the port is chosen until the server has
    stopped and the app's Runner has shut down after it (a running job cancelled, its child
    waited for): two starts at once make one server and one secret, the other hands over to it.

    With --quit it stops the app of the instance instead (stop_running) and creates nothing, not
    even the instance folder, its log or app.lock: exit code 0 when no app of the instance runs
    or once it has stopped, 2 when the instance cannot be located (a --config that is no file),
    its secret cannot be read, or the app has not stopped within QUIT_TIMEOUT.

    With --url it prints the start URL of the running app of the instance (_url), creating
    nothing either: exit code 0 with the URL on stdout, 1 with nothing on stdout when no app of
    the instance runs, 2 as for --quit when the instance cannot be located or its secret cannot
    be read."""
    parser = argparse.ArgumentParser(
        prog="spine-app", allow_abbrev=False,
        description="The local app on 127.0.0.1: an overview of the instance in the browser.")
    parser.add_argument("--config", metavar="PATH", default=None,
                        help="the spine.toml of the instance; its folder is the instance "
                             "(default: the user's instance folder, created on the first start)")
    exclusive = parser.add_mutually_exclusive_group()
    exclusive.add_argument("--no-browser", action="store_true",
                           help="do not open the browser")
    exclusive.add_argument("--quit", action="store_true",
                           help="stop the app of the instance, if it runs, and wait until it "
                                "has stopped")
    exclusive.add_argument("--url", action="store_true",
                           help="print the start URL of the running app of the instance (it "
                                "carries the key); exit code 1 when none runs")
    args = parser.parse_args(argv)
    if args.quit:
        return _quit(args.config)
    if args.url:
        return _url(args.config)
    try:
        instance = open_instance(args.config)
        configure_logging(instance)
    except (InstanceError, OSError) as exc:
        return _fail(f"spine-app: {exc}")
    settings = read_app_settings(instance.config_path)
    if settings.error is not None:
        print(f"spine-app: {settings.error}", file=sys.stderr)
        log.warning("%s", settings.error)

    timeout = START_TIMEOUT                 # read now, so that a test can lower it
    try:
        lock, running, secret = wait_for_turn(instance, timeout=timeout)
    except (InstanceError, OSError) as exc:     # a broken secret, an app.lock it cannot open
        return _fail(f"spine-app: {exc}", logged=True)
    if running is not None:
        if not args.no_browser:
            webbrowser.open(start_url(running, secret))
        print(f"spine-app is already running: http://{HOST}:{running}")
        return 0
    if lock is None:
        return _fail(f"spine-app: another start of this instance holds {instance.app_lock} "
                     f"and does not answer within {timeout:g} s", logged=True)
    with lock:
        try:
            secret = load_or_create_secret(instance)
        except (InstanceError, OSError) as exc:
            return _fail(f"spine-app: {exc}", logged=True)
        return _serve_locked(instance, secret, settings.port, browser=not args.no_browser)


def _serve_locked(instance: Instance, secret: str, preferred: int, *, browser: bool) -> int:
    """Serve the app of `instance` while this start holds its lock (main says the exit codes):
    on `preferred`, the port of [app], when it is free (choose_port), opening the browser on the
    start URL once it serves when `browser`."""
    try:
        import flask        # noqa: F401  (only to check that the extra is installed)
        import waitress     # noqa: F401
    except ImportError:
        return _fail("spine-app needs the app extra: pip install 'spine[app]'", logged=True)

    # Only the holder of the lock chooses a port: two starts would both find the same one free,
    # and the second would fail to bind it.
    port = choose_port(preferred)
    if port != preferred:
        message = f"port {preferred} is taken; using {port}"
        print(f"spine-app: {message}")
        log.info(message)

    def on_ready(port: int) -> None:
        url = f"http://{HOST}:{port}"
        print(f"spine-app: {url}", flush=True)  # without the key: the start URL holds it
        log.info("serving on %s", url)
        if browser:
            webbrowser.open(start_url(port, secret))

    try:
        serve(instance, port=port, secret=secret, on_ready=on_ready)
    except OSError as exc:              # a bind that lost a race, an app.json it cannot write
        reason = os_reason(exc)
        if exc.filename is not None:
            reason = f"{reason}: {exc.filename}"
        return _fail(f"spine-app: cannot serve on {HOST}:{port}: {reason}", logged=True)
    return 0


def _fail(line: str, *, logged: bool = False) -> int:
    """Exit code 2 with `line` on stderr and, `logged` (once configure_logging has run), in the
    log as well (no secret in it)."""
    print(line, file=sys.stderr)
    if logged:
        log.error(line.removeprefix("spine-app: "))
    return 2


def _quit(config: str | None) -> int:
    """spine-app --quit: stop the app of the instance of `config` (stop_running), creating
    nothing (main says the exit codes)."""
    timeout = QUIT_TIMEOUT                  # read now, so that a test can lower it
    try:
        instance = locate_instance(config)
        outcome = "not running"
        secret = read_secret(instance) if _may_run(instance) else None
        if secret is not None:
            outcome = stop_running(instance, secret, timeout=timeout)
    except (InstanceError, OSError) as exc:
        return _fail(f"spine-app: {exc}")
    if outcome == "timeout":
        return _fail(f"spine-app: the app of {instance.home} did not stop within {timeout:g} s")
    print("spine-app stopped" if outcome == "stopped" else "spine-app is not running")
    return 0


def _url(config: str | None) -> int:
    """spine-app --url: print the start URL of the running app of the instance of `config` to
    stdout only (it carries the key: Thalamus opens it when its link "Spine" is clicked), creating
    nothing (main says the exit codes)."""
    try:
        instance = locate_instance(config)
        port = None
        secret = read_secret(instance) if _may_run(instance) else None
        if secret is not None:
            port = find_running(instance, secret)
    except (InstanceError, OSError) as exc:
        return _fail(f"spine-app: {exc}")
    if port is None:
        print("spine-app is not running", file=sys.stderr)
        return 1
    print(start_url(port, secret))
    return 0


def _may_run(instance: Instance) -> bool:
    """Whether an app of `instance` may run: a running app has created both its app.lock and its
    secret. Without either none runs, and try_lock would create the lock (read_secret, which
    --quit and --url use, creates nothing)."""
    return instance.app_lock.exists() and (instance.secrets_dir / "app.secret").exists()


def wait_for_turn(instance: Instance, *, timeout: float = START_TIMEOUT,
                  interval: float = 0.2) -> tuple[InstanceLock | None, int | None, str | None]:
    """Wait until this start may run the app of `instance`, for up to `timeout` seconds. Each
    round reads the secret (read_secret) and, when there is one, asks find_running, then tries
    try_lock, then sleeps `interval`: (None, port, secret) once an app of the instance answers on
    port, (lock, None, secret or None) once the lock is this start's (the holder creates a
    missing secret: load_or_create_secret), (None, None, …) when neither happened in time.
    Without a secret no app runs yet: the start that holds the lock has not made it. The order
    covers both ways another start ends its turn: it comes up (it answers) or goes down (it
    releases the lock). A secret file read_secret refuses is an InstanceError, an app.lock that
    cannot be opened an OSError (try_lock)."""
    deadline = time.monotonic() + timeout
    while True:
        secret = read_secret(instance)
        port = find_running(instance, secret) if secret is not None else None
        if port is not None:
            return None, port, secret
        lock = try_lock(instance)
        if lock is not None:
            return lock, None, secret
        if time.monotonic() >= deadline:
            return None, None, secret
        time.sleep(interval)


def stop_running(instance: Instance, secret: str, *, timeout: float = QUIT_TIMEOUT,
                 interval: float = 0.2) -> str:
    """Stop the app of `instance` and wait until it has stopped, for up to `timeout` seconds:
    "not running" when the instance's lock is free (no app of the instance runs, also one that
    ended meanwhile), "stopped" once the app has released it after it was asked to quit,
    "timeout" when neither happened in time. Each round tries the lock first; while it is held,
    once find_running proves that the app holds `secret` on the port of app.json, the app there
    is asked to quit (_request_quit), once; then it sleeps `interval`. Without that proof
    nothing is sent: an app.json may be left behind by a crash and name a port where another
    program listens by now, and a start that holds the lock but does not answer yet is waited
    for. Whether the request got through, the following rounds of try_lock decide. An app.lock
    that does not exist is "not running" (it is not created); one that cannot be opened is an
    OSError."""
    if not instance.app_lock.exists():
        return "not running"
    deadline = time.monotonic() + timeout
    asked = False
    while True:
        lock = try_lock(instance)
        if lock is not None:
            lock.release()
            return "stopped" if asked else "not running"
        if not asked:
            port = find_running(instance, secret)
            if port is not None:
                _request_quit(port, secret)
                asked = True
        if time.monotonic() >= deadline:
            return "timeout"
        time.sleep(interval)


def _request_quit(port: int, secret: str, *, timeout: float = 5.0) -> None:
    """Ask the app on 127.0.0.1:`port` to quit as its page does with "Cancel the run and quit":
    GET /start with the secret as key answers 303 with the cookie of this start of the app (the
    redirect is not followed), then POST /quit with that cookie, from the app's own origin, with
    cancel=1. A running job is cancelled; a restore, which cannot be cancelled, is waited for
    until it is done, and only then the app quits. `timeout` holds per connect and read. A
    request that fails (an OSError, an http.client.HTTPException, no cookie: the app may have
    ended meanwhile) is no error: the caller's rounds of try_lock decide. Neither the secret nor
    the cookie is logged."""
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)     # no proxy, unlike urllib
    try:
        conn.request("GET", f"/start?key={quote(secret, safe='')}")
        response = conn.getresponse()
        response.read()
        jar = SimpleCookie()
        for header in response.msg.get_all("Set-Cookie") or []:
            jar.load(header)
        if not jar:
            return
        cookie = "; ".join(f"{morsel.key}={morsel.coded_value}" for morsel in jar.values())
        conn.request("POST", "/quit", body="cancel=1", headers={
            "Cookie": cookie, "Origin": f"http://{HOST}:{port}",
            "Content-Type": "application/x-www-form-urlencoded"})
        conn.getresponse().read()
    except (OSError, CookieError, http.client.HTTPException):
        pass
    finally:
        conn.close()


def choose_port(preferred: int) -> int:
    """`preferred` when nothing accepts connections on 127.0.0.1:`preferred` and it can be
    bound there, else a free port of the OS (a bind on port 0). The connect probe comes first:
    on macOS a bind with SO_REUSEADDR on 127.0.0.1 succeeds beside a program listening on all
    addresses on the same port. The bind probe binds the way waitress does, with SO_REUSEADDR on
    POSIX: a port that only holds closed connections of an app that just quit (TIME_WAIT, which
    refuses connections) counts as free, so a quick restart keeps its port."""
    if _accepts_connections(preferred):
        return _bound_port(0)
    try:
        return _bound_port(preferred)
    except OSError:
        return _bound_port(0)


def _accepts_connections(port: int, timeout: float = 1.0) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((HOST, port)) == 0


def _bound_port(port: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name == "posix":      # on Windows SO_REUSEADDR would bind over a listening port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        return sock.getsockname()[1]


def find_running(instance: Instance, secret: str, *, timeout: float = 1.0) -> int | None:
    """The port in the app.json of `instance` when GET /health there answers within `timeout`
    (per connect and read) as the app of this instance and proves that it holds `secret`: the
    request carries a fresh random nonce, and the answer must hold health_proof(secret, nonce).
    None otherwise, also for a missing or broken app.json (one left behind by a crash, or
    pointing at another program, which may even answer with the instance id: that is no
    secret). Only then may the caller open the start URL there, which carries the secret."""
    port = _read_app_json(instance).get("port")
    if not isinstance(port, int):           # a port out of range fails below as an OSError
        return None
    nonce = secrets.token_hex(16)
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)     # no proxy, unlike urllib
    try:
        conn.request("GET", f"/health?nonce={nonce}")
        response = conn.getresponse()
        answer = json.loads(response.read()) if response.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()
    if not (isinstance(answer, dict) and answer.get("app") == "spine-app"
            and answer.get("instance") == instance.instance_id):
        return None
    proof = answer.get("proof")
    # Compared as bytes: hmac.compare_digest refuses a str that is not ASCII.
    if isinstance(proof, str) and hmac.compare_digest(
            proof.encode("utf-8", "replace"), health_proof(secret, nonce).encode("ascii")):
        return port
    return None


def start_url(port: int, secret: str) -> str:
    """The URL that sets the instance's cookie: the browser opens it, nothing logs it."""
    return f"http://{HOST}:{port}/start?key={quote(secret, safe='')}"


def serve(instance: Instance, *, port: int, secret: str, on_ready: Callable[[int], None]) -> None:
    """Serve the app of `instance` with waitress on 127.0.0.1:`port` (0: a port of the OS) until
    POST /quit (the page's "Quit", spine-app --quit), Ctrl-C, or (called on the main thread) SIGTERM
    or SIGHUP: kill, a closed terminal or logging out stop it as a quit does (_stop_on_signals).
    First it removes the copies of the SSOT an earlier app left (remove_ssot_copies), sets up the
    home wiki (home_wiki.ensure_home_wiki; a message of it, or an error it raises, is logged, its
    waiting for an author as information) and starts the companion apps [app] switches on, without
    waiting for them (_start_companions). Once it listens, it writes app.json ({"port", "pid",
    "instance"}) and calls on_ready with the port it got. At the end it stops waitress's worker
    threads, closes the server, removes app.json if it still holds this process's pid (a later start
    may have written its own), shuts the app's Runner down (a job still running is cancelled with
    its child) and puts the signal handlers it replaced back. A port it cannot bind, or an app.json
    it cannot write, is an OSError."""
    import waitress
    from spine_app import home_wiki
    from spine_app.web import create_app

    remove_ssot_copies(instance)
    # Before the app answers: its pages read the home wiki that this sets up. A failure stops
    # nothing, not even an unforeseen error: its message goes into the log, and the next start
    # tries again.
    try:
        message = home_wiki.ensure_home_wiki(instance.config_path)
    except Exception:
        log.exception("cannot set up the home wiki")
    else:
        if message == home_wiki.AUTHOR_MISSING:
            log.info("%s", message)             # it waits; the settings ask for the author
        elif message is not None:
            log.warning("%s", message)
    _start_companions(instance)
    once = threading.Lock()

    def shutdown() -> None:
        # POST /quit calls this in one of waitress's worker threads once its page has gone out.
        # The stop runs as a thunk of the server's trigger in its own loop: closing the server
        # from this thread would pull the sockets from under the loop's select (EBADF). The
        # first call only: the trigger is closed by the stop.
        if once.acquire(blocking=False):
            server.trigger.pull_trigger(lambda: _stop(server))

    runner = Runner(instance.config_path, instance.logs_dir)
    replaced: dict[int, object] = {}
    try:
        app = create_app(instance, secret=secret, port=port, shutdown=shutdown, runner=runner)
        server = waitress.create_server(app, host=HOST, port=port, threads=4)
        port = int(server.effective_port)       # waitress gives it as a string (getnameinfo)
        app.config["PORT"] = port               # the guard's port: the real one when `port` was 0
        try:
            instance.app_json.write_text(
                json.dumps({"port": port, "pid": os.getpid(), "instance": instance.instance_id}),
                encoding="utf-8")
            replaced = _stop_on_signals(shutdown)
            on_ready(port)
            server.run()
            log.info("stopped")
        finally:
            # A quit has stopped the threads and closed the server already, Ctrl-C (server.run)
            # the threads; an app.json that could not be written has done neither. From here on
            # a shutdown (a late signal) does nothing: the trigger it would pull is closed below.
            once.acquire(blocking=False)
            server.task_dispatcher.shutdown()
            server.close()
            _remove_own_app_json(instance)
    finally:
        # After the server: no request can start a job any more. A quit with "Cancel the run
        # and quit" has cancelled the job already; this waits for its child, or for a
        # restore (not cancellable) until it is done. A signal meanwhile finds the stop done
        # and changes nothing.
        try:
            runner.shutdown()
        finally:
            for signum, handler in replaced.items():
                signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def _start_companions(instance: Instance) -> None:
    """Start each companion app whose switch in [app] of `instance` is on (Thalamus, Colliculus)
    with its spine.toml included (a running one takes the include over: Companion.start) without
    waiting for it (Companion.start_in_background, which the overview's card shows meanwhile). It
    runs detached and outlives the app. One not installed, or a start that fails, stops nothing: it
    goes into the log, and the next start tries again."""
    for app in switched_on(read_app_settings(instance.config_path)):
        exe = app.find()
        if exe is None:
            log.warning("%s is switched on but not installed; reinstall Spine with Dr.Thimble",
                        app.title)
        else:
            app.start_in_background(exe, instance.config_path, instance.logs_dir)


def _stop_on_signals(stop: Callable[[], None]) -> dict[int, object]:
    """Have SIGTERM and SIGHUP (where there is one) call `stop`, when called on the main thread
    (only there can Python set handlers); the handlers they had, to put back. Without them the
    default action would end the process without serve's cleanup, and the child of a running
    job, in a process group of its own, would live on. A signal that is ignored stays ignored:
    under `nohup spine-app &` closing the terminal must not stop the app. `stop` runs in a
    thread of its own: the handler runs on the main thread between two bytecodes of the
    server's loop, possibly while that holds the lock `stop` needs (waitress's trigger)."""
    if threading.current_thread() is not threading.main_thread():
        return {}

    def handler(signum, frame) -> None:
        threading.Thread(target=stop, name="spine-app-signal-stop", daemon=True).start()

    replaced = {}
    for name in ("SIGTERM", "SIGHUP"):
        signum = getattr(signal, name, None)
        if signum is not None and signal.getsignal(signum) is not signal.SIG_IGN:
            replaced[signum] = signal.signal(signum, handler)
    return replaced


def _stop(server) -> None:
    """Stop waitress's `server` from within its loop: let the running requests finish (the page
    of /quit) and drop the queued ones, mark every connection to close once it has sent what it
    holds (waitress's own way of closing an idle one), then close the listening socket and the
    trigger. The loop, and with it server.run(), ends once the last connection has closed."""
    server.task_dispatcher.shutdown()
    for channel in list(server.active_channels.values()):
        channel.will_close = True
    server.close()


def _remove_own_app_json(instance: Instance) -> None:
    if _read_app_json(instance).get("pid") == os.getpid():
        instance.app_json.unlink(missing_ok=True)


def _read_app_json(instance: Instance) -> dict:
    """The app.json of `instance` as written ({"port", "pid", "instance"}); {} when it is missing,
    cannot be read, or holds no JSON object (a crash may leave a broken one behind)."""
    try:
        data = json.loads(instance.app_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def configure_logging(instance: Instance) -> None:
    """Log the app (logger spine_app) and its server (waitress) at INFO into logs/app.log of
    `instance`, rotated at LOG_MAX_BYTES with LOG_BACKUPS old files. The file is opened here, so
    a log that cannot be written is an OSError of this call. No record holds a secret: only the
    app's root URL http://127.0.0.1:<port> is logged, never the start URL with its key, and
    requests are not logged."""
    handler = RotatingFileHandler(instance.logs_dir / "app.log", maxBytes=LOG_MAX_BYTES,
                                  backupCount=LOG_BACKUPS, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for name in ("spine_app", "waitress"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
