"""The start of the app (spine-app): it opens the instance, hands over to an app of the same
instance that already runs, or picks a port, serves the app with waitress on 127.0.0.1 and opens
the browser on the start URL; the app runs until its page "Beenden" quits it.

The module imports without the app extra (the entry point must resolve, and handing over needs
no Flask): Flask and waitress are imported within main and serve only."""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import socket
import sys
import threading
import webbrowser
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from urllib.parse import quote

from spine_app.instance import Instance, InstanceError, load_or_create_secret, open_instance
from spine_app.settings import AppSettingsError, read_app_settings

HOST = "127.0.0.1"          # the only address the app listens on; there is no option for another
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3

log = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """spine-app [--config PATH] [--no-browser]. Exit code 0 once the app has quit or after
    handing over to a running one; 2 when the instance cannot be opened (the message on stderr
    names the path, never the secret) or the app extra is missing."""
    parser = argparse.ArgumentParser(
        prog="spine-app", allow_abbrev=False,
        description="The local app on 127.0.0.1: an overview of the instance in the browser.")
    parser.add_argument("--config", metavar="PATH", default=None,
                        help="the spine.toml of the instance; its folder is the instance "
                             "(default: the user's instance folder, created on the first start)")
    parser.add_argument("--no-browser", action="store_true",
                        help="do not open the browser")
    args = parser.parse_args(argv)

    try:
        instance = open_instance(args.config)
        settings = read_app_settings(instance.config_path)
        configure_logging(instance)
        secret = load_or_create_secret(instance)
    except (InstanceError, AppSettingsError, OSError) as exc:
        print(f"spine-app: {exc}", file=sys.stderr)
        return 2

    running = find_running(instance)
    if running is not None:
        if not args.no_browser:
            webbrowser.open(start_url(running, secret))
        print(f"spine-app is already running: http://{HOST}:{running}")
        return 0

    try:
        import flask        # noqa: F401  (only to check that the extra is installed)
        import waitress     # noqa: F401
    except ImportError:
        print("spine-app needs the app extra: pip install 'spine[app]'", file=sys.stderr)
        return 2

    port = choose_port(settings.port)
    if port != settings.port:
        message = f"port {settings.port} is taken; using {port}"
        print(f"spine-app: {message}")
        log.info(message)

    def on_ready(port: int) -> None:
        url = f"http://{HOST}:{port}"
        print(f"spine-app: {url}", flush=True)      # without the key: the start URL holds it
        log.info("serving on %s", url)
        if not args.no_browser:
            webbrowser.open(start_url(port, secret))

    serve(instance, port=port, secret=secret, on_ready=on_ready)
    return 0


def choose_port(preferred: int) -> int:
    """`preferred` when it can be bound on 127.0.0.1, else a free port of the OS (a bind on port
    0). The probe binds the way waitress does, with SO_REUSEADDR on POSIX: a port that only
    holds closed connections of an app that just quit counts as free, so a quick restart keeps
    its port. (On macOS that also lets a bind on 127.0.0.1 succeed beside a program listening on
    all addresses on the same port; waitress would bind there as well.)"""
    try:
        return _bound_port(preferred)
    except OSError:
        return _bound_port(0)


def _bound_port(port: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name == "posix":      # on Windows SO_REUSEADDR would bind over a listening port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        return sock.getsockname()[1]


def find_running(instance: Instance, *, timeout: float = 1.0) -> int | None:
    """The port in the app.json of `instance` when GET /health there answers within `timeout`
    (per connect and read) as the app of this instance; None otherwise, also for a missing or
    broken app.json (one left behind by a crash, or pointing at another program)."""
    try:
        data = json.loads(instance.app_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    port = data.get("port") if isinstance(data, dict) else None
    if not isinstance(port, int):           # a port out of range fails below as an OSError
        return None
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)     # no proxy, unlike urllib
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        answer = json.loads(response.read()) if response.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()
    if (isinstance(answer, dict) and answer.get("app") == "spine-app"
            and answer.get("instance") == instance.instance_id):
        return port
    return None


def start_url(port: int, secret: str) -> str:
    """The URL that sets the instance's cookie: the browser opens it, nothing logs it."""
    return f"http://{HOST}:{port}/start?key={quote(secret, safe='')}"


def serve(instance: Instance, *, port: int, secret: str, on_ready: Callable[[int], None]) -> None:
    """Serve the app of `instance` with waitress on 127.0.0.1:`port` (0: a port of the OS) until
    POST /quit (or Ctrl-C). Once it listens, it writes app.json ({"port", "pid", "instance"})
    and calls on_ready with the port it got. At the end it removes app.json if it still holds
    this process's pid (a later start may have written its own)."""
    import waitress
    from spine_app.web import create_app

    once = threading.Lock()

    def shutdown() -> None:
        # POST /quit calls this in one of waitress's worker threads once its page has gone out.
        # The stop runs as a thunk of the server's trigger in its own loop: closing the server
        # from this thread would pull the sockets from under the loop's select (EBADF). The
        # first call only: the trigger is closed by the stop.
        if once.acquire(blocking=False):
            server.trigger.pull_trigger(lambda: _stop(server))

    app = create_app(instance, secret=secret, port=port, shutdown=shutdown)
    server = waitress.create_server(app, host=HOST, port=port, threads=4)
    port = int(server.effective_port)       # waitress gives it as a string (getnameinfo)
    app.config["PORT"] = port               # the guard's port: the real one when `port` was 0
    try:
        instance.app_json.write_text(
            json.dumps({"port": port, "pid": os.getpid(), "instance": instance.instance_id}),
            encoding="utf-8")
        on_ready(port)
        server.run()
        log.info("stopped")
    finally:
        server.close()                      # after Ctrl-C; after a quit it is closed already
        _remove_own_app_json(instance)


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
    try:
        data = json.loads(instance.app_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("pid") == os.getpid():
        instance.app_json.unlink(missing_ok=True)


def configure_logging(instance: Instance) -> None:
    """Log the app (logger spine_app) and its server (waitress) at INFO into logs/app.log of
    `instance`, rotated at LOG_MAX_BYTES with LOG_BACKUPS old files. The file is opened here, so
    a log that cannot be written is an OSError of this call. No record holds a secret: the start
    URL is logged without its key, and requests are not logged."""
    handler = RotatingFileHandler(instance.logs_dir / "app.log", maxBytes=LOG_MAX_BYTES,
                                  backupCount=LOG_BACKUPS, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for name in ("spine_app", "waitress"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
