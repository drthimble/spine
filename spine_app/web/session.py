"""The session of one start of the app: the start URL that sets the instance's cookie (GET
/start), the health check the launcher asks (GET /health) and quitting (POST /quit). The start
and the health check are the routes a request without the cookie reaches
(security.OPEN_ENDPOINTS)."""
from __future__ import annotations

import flask

from spine_app.instance import HEALTH_NONCE, health_proof
from spine_app.web.release import update_status
from spine_app.web.security import matches
from spine_app.web.state import app_state

COOKIE_MAX_AGE = 31_536_000         # a year: it outlives a restart of the browser, not of the app

bp = flask.Blueprint("session", __name__)


@bp.get("/start")
def start():
    # The cookie gets the value of this start of the app (the state's token) when the key is
    # the app's secret.
    state = app_state()
    if not matches(flask.request.args.get("key"), state.secret):
        flask.abort(403, "key")
    # 303 to the overview: the address bar no longer shows the key.
    response = flask.redirect(flask.url_for("overview.page"), code=303)
    response.set_cookie(state.cookie, state.token, max_age=COOKIE_MAX_AGE, path="/",
                        httponly=True, samesite="Strict")
    return response


@bp.get("/health")
def health():
    # The launcher's challenge: with a nonce the answer carries the proof of the secret (never
    # the secret itself), so the launcher hands the start URL only to this app.
    state = app_state()
    answer = {"app": "spine-app", "instance": state.instance.instance_id}
    # For the page of an update, which the Spine it has started does not know yet (no cookie).
    status = update_status()
    if status is not None:
        answer["update"] = status
    nonce = flask.request.args.get("nonce", "")
    if HEALTH_NONCE.fullmatch(nonce):
        answer["proof"] = health_proof(state.secret, nonce)
    return answer


@bp.post("/quit", endpoint="quit")
def quit_app():
    # During a run the page asks first; with cancel=1 the run is cancelled, and the launcher's
    # runner.shutdown() waits for its child at the end. A restore, which cannot be cancelled,
    # runs on, and runner.shutdown() waits until it is done.
    state = app_state()
    if flask.request.form.get("cancel") == "1":
        state.runner.cancel()
    elif state.runner.busy:
        return flask.render_template("quit_running.html", job=state.runner.current())
    response = flask.make_response(flask.render_template("bye.html"))
    response.call_on_close(state.shutdown)      # after the page has gone out, not before
    return response
