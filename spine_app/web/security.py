"""The guards of a web app on 127.0.0.1 (spec §5.11). Any web page in the same browser can send
requests to it, and on a machine with several users anyone can reach 127.0.0.1. So every request
must name the app's own host (against DNS rebinding), every changing request must come from the
app's own pages (against forms of foreign pages), and every request but the start, the health
check and the static files must carry the instance's cookie with the value of this start of the
app, which only the start URL with the app's secret sets (against other users and forged
requests outside a browser). And no answer may be shown in a frame: a page on another port of
127.0.0.1 is the same site for the browser (SameSite ignores ports) and could otherwise frame
the app and trick clicks into it."""
from __future__ import annotations

import hmac

import flask

from spine_app.instance import Instance

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})            # they never change anything
OPEN_ENDPOINTS = frozenset({"session.start", "session.health", "static"})
NO_FRAMING = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}


def cookie_name(instance: Instance) -> str:
    """The name of the instance's cookie. A browser keeps cookies apart by host, not by port, so
    two instances on 127.0.0.1 need two names to neither overwrite nor accept each other's."""
    return f"spine_app_{instance.instance_id}"


def allowed_hosts(port: int) -> frozenset[str]:
    """The Host values the app answers to on `port`."""
    return frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})


def matches(value: str | None, secret: str) -> bool:
    """Whether `value` is `secret` (the app's secret or a start's cookie value), compared in
    constant time. Compared as bytes, since hmac.compare_digest refuses a str that is not ASCII,
    and such a value must be refused, not fail."""
    return value is not None and hmac.compare_digest(value.encode("utf-8", "replace"),
                                                     secret.encode("utf-8"))


def install_guard(app: flask.Flask, *, token: str, cookie: str) -> None:
    """Check every request of `app` before its view, in this order:

    1. Its Host is one of allowed_hosts(app.config["PORT"]), else 403. The port is read per
       request: a server started on port 0 learns its port only after the app exists and then
       sets app.config["PORT"].
    2. A method other than GET, HEAD and OPTIONS comes from the app's own pages, else 403: its
       Origin is the app's origin, or, without an Origin, its Referer lies below it.
    3. Outside the start, the health check and the static files the cookie `cookie` holds
       `token`, the value of this start of the app (never the app's secret), else 401 with the
       page that asks to open the app through its shortcut. A request of htmx (HX-Request: a
       tab of an earlier start that still polls) gets HX-Refresh as well: htmx swaps no 401,
       so the tab loads anew and shows that page.

    A 403 carries why as its description, "host" or "origin", for the app's 403 handler, whose
    page says it in the request's language (FORBIDDEN_REASONS). Every response, a refusal as
    well, carries NO_FRAMING: no page may show the app in a frame.
    """
    def guard() -> tuple[str, int, dict[str, str]] | None:
        request = flask.request
        if request.host not in allowed_hosts(app.config["PORT"]):
            flask.abort(403, "host")
        if request.method not in SAFE_METHODS and not _from_own_page(request):
            flask.abort(403, "origin")
        if (request.endpoint not in OPEN_ENDPOINTS
                and not matches(request.cookies.get(cookie), token)):
            headers = {"HX-Refresh": "true"} if "HX-Request" in request.headers else {}
            return flask.render_template("locked.html"), 401, headers
        return None

    def forbid_framing(response: flask.Response) -> flask.Response:
        response.headers.update(NO_FRAMING)
        return response

    app.before_request(guard)
    app.after_request(forbid_framing)


def _from_own_page(request: flask.Request) -> bool:
    own = f"http://{request.host}"
    origin = request.headers.get("Origin")
    if origin is not None:
        return origin == own
    return request.headers.get("Referer", "").startswith(own + "/")
