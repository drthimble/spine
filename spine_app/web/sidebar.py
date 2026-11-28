"""Whether the sidebar is folded to a rail of icons: the browser's cookie, set by the button in
the sidebar (POST /sidebar), as the language (language.py). The page is rendered folded or not,
so it does not jump while it loads; a window too narrow for the sidebar shows it as a bar on top
either way (base.css). Like every form, the button passes the guard (security.install_guard)."""
from __future__ import annotations

import flask

from spine_app.instance import Instance
from spine_app.version import installed_version, split_version
from spine_app.web.language import COOKIE_MAX_AGE, local_target
from spine_app.web.state import app_state

FOLDED = "1"

bp = flask.Blueprint("sidebar", __name__)


def sidebar_cookie(instance: Instance) -> str:
    """The name of the cookie of the instance's sidebar: per instance, as the language's."""
    return f"spine_side_{instance.instance_id}"


def template_context() -> dict[str, bool | str | None]:
    """What every template of a request gets: whether the sidebar is folded, and Spine's release
    that it names under "Spine" (`spine_release`, None without metadata). The build number only
    the card Instance shows (settings/data.py)."""
    cookie = flask.request.cookies.get(sidebar_cookie(app_state().instance))
    version = installed_version()
    return {"folded": cookie == FOLDED,
            "spine_release": None if version is None else split_version(version)[0]}


@bp.post("/sidebar", endpoint="fold")
def fold():
    # The button of the sidebar: folded "1" or "0", and the page it was sent from.
    folded = flask.request.form.get("folded")
    if folded not in (FOLDED, "0"):
        flask.abort(400)
    response = flask.redirect(local_target(flask.request.form.get("next", "/")), code=303)
    response.set_cookie(sidebar_cookie(app_state().instance), folded, max_age=COOKIE_MAX_AGE,
                        path="/", httponly=True, samesite="Strict")
    return response
