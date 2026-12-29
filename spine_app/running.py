"""The app of an instance that already runs: finding it (app.json, GET /health with a proof of the secret), waiting for
its turn, its start URL, and asking it to quit; also what `--quit` and `--url` print.

The same file, byte for byte, in Spine, Thalamus and Colliculus: a change goes to all three (Dr.Thimble's build_zip.py
compares them). What is an app's own stands in names.py beside it. Imports no web framework: `--quit`, `--url` and
handing over need none."""

from __future__ import annotations

import hmac
import http.client
import json
import logging
import os
import secrets
import socket
import sys
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import quote

from .instance import (
    Instance,
    InstanceError,
    InstanceLock,
    health_proof,
    locate_instance,
    read_secret,
    try_lock,
)
from .names import APP_NAME, COMMAND

HOST = "127.0.0.1"  # where the app is asked (health, quit, its URL) and where its pages answer
START_TIMEOUT = 20.0  # seconds a start waits for another start of the instance to settle
KEY_GRACE = 3.0  # seconds a start that holds the lock may take to make the secret, on the instance's first start

log = logging.getLogger(__name__)


def fail(line: str, *, logged: bool = False) -> int:
    """Exit code 2 with `line` on stderr and, `logged` (once configure_logging has run), in the log as well (no secret
    in it)."""
    print(line, file=sys.stderr)
    if logged:
        log.error("%s", line.removeprefix(f"{COMMAND}: "))
    return 2


def quit_running(config: str | None, *, timeout: float) -> int:
    """--quit: stop the app of the instance of `config` within `timeout` seconds (stop_running), creating nothing."""
    try:
        instance = locate_instance(config)
        outcome = "not running"
        if instance.app_lock.exists():
            outcome = stop_running(instance, read_secret(instance), timeout=timeout)
    except (InstanceError, OSError) as exc:
        return fail(f"{COMMAND}: {exc}")
    if outcome == "timeout" and not instance.secret_path.exists():
        return fail(f"{COMMAND}: {_key_missing(instance)}")
    if outcome == "timeout":
        return fail(f"{COMMAND}: the app of {instance.home} did not stop within {timeout:g} s")
    print(f"{APP_NAME} stopped" if outcome == "stopped" else f"{APP_NAME} is not running")
    return 0


def print_url(config: str | None) -> int:
    """--url: print the start URL of the running app of the instance of `config` to stdout only (it carries the key:
    another app opens it when its link is clicked), creating nothing; exit code 1 when none runs."""
    try:
        instance = locate_instance(config)
        port = secret = None
        if instance.app_lock.exists():  # else no app has ever run, and try_lock would create it
            secret = read_secret(instance)
            port = find_running(instance, secret) if secret is not None else None
            if secret is None:
                lock = try_lock(instance)
                if lock is None:
                    return fail(f"{COMMAND}: {_key_missing(instance)}")
                lock.release()
    except (InstanceError, OSError) as exc:
        return fail(f"{COMMAND}: {exc}")
    if port is None:
        print(f"{APP_NAME} is not running", file=sys.stderr)
        return 1
    print(start_url(port, secret))
    return 0


def _key_missing(instance: Instance) -> str:
    return (
        f"an app of {instance.home} runs, but its key {instance.secret_path} is missing, so it cannot be reached from "
        "here; quit it on its page or end its process"
    )


def wait_for_turn(
    instance: Instance, *, timeout: float = START_TIMEOUT, interval: float = 0.2
) -> tuple[InstanceLock | None, int | None, str | None]:
    """Wait until this start may run the app of `instance`, for up to `timeout` seconds. Each round reads the secret
    (read_secret) and, when there is one, asks find_running, then tries try_lock, then sleeps `interval`: (None, port,
    secret) once an app of the instance answers on port, (lock, None, secret or None) once the lock is this start's
    (the holder creates a missing secret: load_or_create_secret), (None, None, …) when neither happened in time.
    Without a secret no app runs yet: the start that holds the lock has not made it. When it has not after KEY_GRACE, an
    app runs whose secret was deleted, and waiting longer brings nothing: an InstanceError that says so. The order
    covers both ways another start ends its turn: it comes up (it answers) or goes down (it releases the lock). A secret
    file read_secret refuses is an InstanceError, an app.lock that cannot be opened an OSError (try_lock)."""
    began = time.monotonic()
    while True:
        secret = read_secret(instance)
        port = find_running(instance, secret) if secret is not None else None
        if port is not None:
            return None, port, secret
        lock = try_lock(instance)
        if lock is not None:
            return lock, None, secret
        waited = time.monotonic() - began
        if secret is None and waited >= KEY_GRACE:
            raise InstanceError(_key_missing(instance))
        if waited >= timeout:
            return None, None, secret
        time.sleep(interval)


def stop_running(instance: Instance, secret: str | None, *, timeout: float = 15.0, interval: float = 0.2) -> str:
    """Stop the app of `instance` and wait until it has stopped, for up to `timeout` seconds: "not running" when the
    instance's lock is free (no app of the instance runs, also one that ended meanwhile), "stopped" once the app has
    released it after it was asked to quit, "timeout" when neither happened in time. Each round tries the lock first;
    while it is held, once find_running proves that the app holds `secret` on the port of app.json, the app there is
    asked to quit (_request_quit), once; then it sleeps `interval`. Without that proof nothing is sent: an app.json
    may be left behind by a crash and name a port where another program listens by now, and a start that holds the
    lock but does not answer yet is waited for, also while it has not made its secret yet (None). An app.lock that
    does not exist is "not running" (it is not created); one that cannot be opened is an OSError."""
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
            secret = secret or read_secret(instance)
            port = find_running(instance, secret) if secret is not None else None
            if port is not None:
                _request_quit(port, secret)
                asked = True
        if time.monotonic() >= deadline:
            return "timeout"
        time.sleep(interval)


def _request_quit(port: int, secret: str, *, timeout: float = 5.0) -> None:
    """Ask the app on 127.0.0.1:`port` to quit as its page does: GET /start with the secret as key answers 303 with
    the cookie of this start of the app (the redirect is not followed), then POST /quit with that cookie, from the
    app's own origin, with cancel=1: Spine then also cancels a job under way (a restore, which cannot be cancelled, is
    waited for), the others have none. `timeout` holds per connect and read. A request that fails (the app may have
    ended meanwhile) is no error: the caller's rounds of try_lock decide. Neither the secret nor the cookie is
    logged."""
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)  # no proxy, unlike urllib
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
        conn.request(
            "POST",
            "/quit",
            body="cancel=1",
            headers={
                "Cookie": cookie,
                "Origin": f"http://{HOST}:{port}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        conn.getresponse().read()
    except (OSError, CookieError, http.client.HTTPException):
        pass
    finally:
        conn.close()


def accepts_connections(port: int, timeout: float = 1.0) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((HOST, port)) == 0


def find_running(instance: Instance, secret: str, *, timeout: float = 1.0) -> int | None:
    """The port in the app.json of `instance` when GET /health there answers within `timeout` (per connect and read)
    as the app of this instance (`app` APP_NAME, its instance id) and proves that it holds `secret`: the request
    carries a fresh random nonce, and the answer must hold health_proof(secret, nonce). None otherwise, also for a
    missing or broken app.json (one left behind by a crash, or pointing at another program, which may even answer
    with the instance id: that is no secret). Only then may the caller open the start URL there, which carries the
    secret."""
    port = _read_app_json(instance).get("port")
    if not isinstance(port, int):  # a port out of range fails below as an OSError
        return None
    nonce = secrets.token_hex(16)
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)  # no proxy, unlike urllib
    try:
        conn.request("GET", f"/health?nonce={nonce}")
        response = conn.getresponse()
        answer = json.loads(response.read()) if response.status == 200 else None
    except (OSError, ValueError, OverflowError, http.client.HTTPException):
        return None
    finally:
        conn.close()
    if not (
        isinstance(answer, dict) and answer.get("app") == APP_NAME and answer.get("instance") == instance.instance_id
    ):
        return None
    proof = answer.get("proof")
    # Compared as bytes: hmac.compare_digest refuses a str that is not ASCII.
    if isinstance(proof, str) and hmac.compare_digest(
        proof.encode("utf-8", "replace"), health_proof(secret, nonce).encode("ascii")
    ):
        return port
    return None


def start_url(port: int, secret: str) -> str:
    """The URL that sets the instance's cookie: the browser opens it, nothing logs it."""
    return f"http://{HOST}:{port}/start?key={quote(secret, safe='')}"


def remove_own_app_json(instance: Instance) -> None:
    if _read_app_json(instance).get("pid") == os.getpid():
        instance.app_json.unlink(missing_ok=True)


def _read_app_json(instance: Instance) -> dict:
    """The app.json of `instance` as written ({"port", "pid", "instance"}); {} when it is missing, cannot be read, or
    holds no JSON object (a crash may leave a broken one behind)."""
    try:
        data = json.loads(instance.app_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}

