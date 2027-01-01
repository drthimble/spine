"""The start of the app (spine-app): it opens the instance, hands over to an app of the same
instance that already runs (or waits for its turn while another start of the instance comes up
or goes down), or takes the instance's lock, picks a port, serves the app with waitress on
127.0.0.1 and opens the browser on the start URL; the app runs until its page "Quit" or
`spine-app --quit` (which asks it over HTTP, as the page does) quits it, or until the end of the
session sends it SIGTERM or SIGHUP. `spine-app --url` prints the start URL of the running app (for
Thalamus' link to Spine). `spine-app --backup-list` prints what an update must save
(backup_list).

The module imports without the app extra (the entry point must resolve, and handing over needs
no Flask): Flask and waitress are imported within main and serve only."""
# Counterparts: Thalamus' src/thalamus/app/launcher.py and Colliculus' colliculus_app/launcher.py. Finding, waiting for
# and quitting a running app is the same file in all three (running.py); serving is each app's own.
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from logging.handlers import RotatingFileHandler

from spine.errtext import os_reason
from spine_app.actions import STOP_GRACE, Runner
from spine_app.app_table import read_app_settings
from spine_app.companions import switched_on
from spine_app.instance import (Instance, InstanceError, load_or_create_secret, locate_instance,
                                open_instance)
from spine_app.running import (HOST, START_TIMEOUT, accepts_connections, fail, print_url,
                               quit_running, remove_own_app_json, start_url, wait_for_turn)
from spine_app.ssot_copies import remove_ssot_copies
from spine_app.update_prepare import remove_new, saving

LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3
# Seconds --quit waits for the app of the instance to stop. The app releases its lock only once
# its Runner has shut down, which takes up to STOP_GRACE + 5 s (a cancelled child gets
# STOP_GRACE before the kill); derived from it, so that the two cannot drift apart. A running
# restore is waited for until it is done (Runner.shutdown): it takes seconds.
QUIT_TIMEOUT = STOP_GRACE + 10.0
# Seconds a start asks again whether an update works on the data, before it refuses: the helper
# starts Spine just before it ends, and where it could not write state.json that still says so.
SAVING_WAIT = 5.0

log = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """spine-app [--config PATH] [--no-browser | --quit | --url | --backup-list].
    Exit code 0 once the app has quit or after handing over to a running one; 2 when the instance
    cannot be opened (the message on stderr names the path, never the secret), another start of the
    instance holds its lock and does not answer within START_TIMEOUT, an update is saving the data
    or putting them back (update_prepare.saving) and still is after SAVING_WAIT, the app extra is
    missing, or the server cannot start (its port was taken meanwhile, app.json cannot be written).
    Once the log is set up, a message of exit code 2 goes there as well. A spine.toml the app cannot
    use (no UTF-8, no TOML, a bad [app]) stops nothing: its error goes to stderr and the log, and
    the app starts with the default settings and shows the error on its pages. The lock is held from
    before the secret is created (on the first start; later ones read it) and the port is chosen
    until the server has stopped and the app's Runner has shut down after it (a running job
    cancelled, its child waited for): two starts at once make one server and one secret, the other
    hands over to it.

    With --quit it stops the app of the instance instead (running.stop_running) and creates nothing, not
    even the instance folder, its log or app.lock: exit code 0 when no app of the instance runs
    or once it has stopped, 2 when the instance cannot be located (a --config that is no file),
    its secret cannot be read, or the app has not stopped within QUIT_TIMEOUT.

    With --url it prints the start URL of the running app of the instance (running.print_url), creating
    nothing either: exit code 0 with the URL on stdout, 1 with nothing on stdout when no app of
    the instance runs, 2 as for --quit when the instance cannot be located or its secret cannot
    be read.

    With --backup-list it prints what an update must save of the instance (backup_list) as one
    line of ASCII JSON on stdout, creating nothing: exit code 0, with empty lists when there is no
    instance yet; 2 with the reason on stderr when the instance cannot be located, its
    spine.toml cannot be used or a path of it may not be looked at."""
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
    exclusive.add_argument("--backup-list", action="store_true",
                           help="print, as JSON, the databases, files and folders an update "
                                "must save")
    args = parser.parse_args(argv)
    if args.quit:
        return quit_running(args.config, timeout=QUIT_TIMEOUT)
    if args.url:
        return print_url(args.config)
    if args.backup_list:
        return print_backup_list(args.config)
    try:
        instance = open_instance(args.config)
        configure_logging(instance)
    except (InstanceError, OSError) as exc:
        return fail(f"spine-app: {exc}")
    settings = read_app_settings(instance.config_path)
    if settings.error is not None:
        print(f"spine-app: {settings.error}", file=sys.stderr)
        log.warning("%s", settings.error)
    if _still_saving(instance):
        return fail("spine-app: an update of Dr.Thimble is saving the data or putting them back; "
                    "Spine opens again when it is done", logged=True)

    timeout = START_TIMEOUT                 # read now, so that a test can lower it
    try:
        lock, running, secret = wait_for_turn(instance, timeout=timeout)
    except (InstanceError, OSError) as exc:     # a broken secret, an app.lock it cannot open
        return fail(f"spine-app: {exc}", logged=True)
    if running is not None:
        if not args.no_browser:
            webbrowser.open(start_url(running, secret))
        print(f"spine-app is already running: http://{HOST}:{running}")
        return 0
    if lock is None:
        return fail(f"spine-app: another start of this instance holds {instance.app_lock} "
                    f"and does not answer within {timeout:g} s", logged=True)
    with lock:
        try:
            secret = load_or_create_secret(instance)
        except (InstanceError, OSError) as exc:
            return fail(f"spine-app: {exc}", logged=True)
        return _serve_locked(instance, secret, settings.port, browser=not args.no_browser)


def _still_saving(instance: Instance) -> bool:
    """update_prepare.saving, asked for up to SAVING_WAIT until it says no."""
    end = time.monotonic() + SAVING_WAIT
    while saving(instance):
        if time.monotonic() >= end:
            return True
        time.sleep(0.1)
    return False


def print_backup_list(config: str | None) -> int:
    """--backup-list: main says the output and the exit codes. json.dumps' ASCII, since a helper
    reads it through a pipe, whose encoding on Windows is not UTF-8."""
    from spine_app.backup_list import ListError, backup_list

    try:
        found = backup_list(locate_instance(config))
    except (InstanceError, ListError) as exc:
        return fail(f"spine-app: {exc}")
    print(json.dumps(found))
    return 0


def _serve_locked(instance: Instance, secret: str, preferred: int, *, browser: bool) -> int:
    """Serve the app of `instance` while this start holds its lock (main says the exit codes):
    on `preferred`, the port of [app], when it is free (choose_port), opening the browser on the
    start URL once it serves when `browser`."""
    try:
        import flask        # noqa: F401  (only to check that the extra is installed)
        import waitress     # noqa: F401
    except ImportError:
        return fail("spine-app needs the app extra: pip install 'drthimble-spine[app]'", logged=True)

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
        return fail(f"spine-app: cannot serve on {HOST}:{port}: {reason}", logged=True)
    return 0


def choose_port(preferred: int) -> int:
    """`preferred` when nothing accepts connections on 127.0.0.1:`preferred` and it can be
    bound there, else a free port of the OS (a bind on port 0). The connect probe comes first:
    on macOS a bind with SO_REUSEADDR on 127.0.0.1 succeeds beside a program listening on all
    addresses on the same port. The bind probe binds the way waitress does, with SO_REUSEADDR on
    POSIX: a port that only holds closed connections of an app that just quit (TIME_WAIT, which
    refuses connections) counts as free, so a quick restart keeps its port."""
    if accepts_connections(preferred):
        return _bound_port(0)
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


def serve(instance: Instance, *, port: int, secret: str, on_ready: Callable[[int], None]) -> None:
    """Serve the app of `instance` with waitress on 127.0.0.1:`port` (0: a port of the OS) until
    POST /quit (the page's "Quit", spine-app --quit), Ctrl-C, or (called on the main thread) SIGTERM
    or SIGHUP: kill, a closed terminal or logging out stop it as a quit does (_stop_on_signals).
    First it removes the copies of the SSOT an earlier app left (remove_ssot_copies) and the
    download of an update that it did not finish (remove_new), sets up the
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
    from spine_app.web.state import EXTENSION

    remove_ssot_copies(instance)
    remove_new(instance.updates_dir)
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
            update.stop()
            server.trigger.pull_trigger(lambda: _stop(server))

    runner = Runner(instance.config_path, instance.logs_dir)
    replaced: dict[int, object] = {}
    try:
        app = create_app(instance, secret=secret, port=port, shutdown=shutdown, runner=runner)
        update = app.extensions[EXTENSION].update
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
            update.stop()
            server.task_dispatcher.shutdown()
            server.close()
            remove_own_app_json(instance)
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
