"""The language of a request and its texts: the browser's cookie (set by the switcher in the
sidebar, POST /language), else its Accept-Language, else English (i18n.pick_language). t() gives
a text of the request's language, in Python (request code) and in Jinja (a global, with `lang`
for <html lang>).

The choice lives in a cookie of the browser, not in the spine.toml: the switcher must work just
when the spine.toml is broken and the app shows its errors, and the app's write path refuses any
change then. Like every form, the switch passes the guard (security.install_guard)."""
from __future__ import annotations

import logging
from collections.abc import Sequence

import flask
from markupsafe import Markup, escape

from spine.messages import CODES, Message, coded, messages_of
from spine_app.i18n import DEFAULT_LANGUAGE, LANGUAGES, MissingKey, catalog, pick_language
from spine_app.instance import Instance
from spine_app.web.state import app_state

log = logging.getLogger(__name__)

COOKIE_MAX_AGE = 31_536_000     # a year: the choice outlives restarts of the browser and the app
# An app.config flag: a missing key fails, as in debug and testing. The app's tests set it, so a
# page that renders a key without a text fails its test (a 500) instead of falling back.
STRICT = "I18N_STRICT"

bp = flask.Blueprint("language", __name__)


def language_cookie(instance: Instance) -> str:
    """The name of the cookie of the instance's language: per instance, as security.cookie_name,
    so two instances on 127.0.0.1 keep their own."""
    return f"spine_lang_{instance.instance_id}"


def current_language() -> str:
    """The language of the current request."""
    if "language" not in flask.g:
        cookie = flask.request.cookies.get(language_cookie(app_state().instance))
        flask.g.language = pick_language(cookie, flask.request.headers.get("Accept-Language"))
    return flask.g.language


def t(key: str, /, count: int | None = None, **params) -> str:
    """The text of `key` in the request's language (Catalog.t). For a key ending in _html it is
    Markup, its parameters escaped first; any other text is plain text, which Jinja escapes.

    A key without a text fails (MissingKey) in debug, testing and with app.config[STRICT], where
    the tests are the loud place; in use the page shows the English text, else the key, and logs
    a warning: the app must not fail over a text."""
    if key.endswith("_html"):
        params = {name: escape(value) for name, value in params.items()}
    lang = current_language()
    try:
        text = catalog(lang).t(key, count, **params)
    except MissingKey:
        app = flask.current_app
        if app.debug or app.testing or app.config.get(STRICT):
            raise
        log.warning("no %s text for %s", lang, key)
        try:
            text = catalog(DEFAULT_LANGUAGE).t(key, count, **params)
        except MissingKey:
            text = key
    return Markup(text) if key.endswith("_html") else text


def core_text(text: str | Message) -> str:
    """A message of the core as a page shows it, in the request's language: a coded message, a
    Message or a text that holds just one and ends with it (a CodedText: a ConfigError's text,
    or `sink 'x': <the message>`, whose place the page names itself), is its catalog text
    core.<code> with its parameters; any other text is shown as it is (the core's English).
    The catalog text of every code needs no parameter beyond the code's own (the catalog
    test)."""
    message = text if isinstance(text, Message) else _ending_message(text)
    if message is None:
        return text
    if message.code not in CODES:          # a Message of a core newer than the app
        log.warning("no text for the message code %s", message.code)
        return message.code
    return t(f"core.{message.code}", **message.params)


def _ending_message(text: str) -> Message | None:
    """The coded message `text` holds (spine.messages.messages_of) when it holds just one and
    ends with its English text; None for any other text, and for a code the core does not know
    or parameters its text lacks (a message of a run's output may carry anything)."""
    held = messages_of(text)
    if len(held) != 1 or held[0].code not in CODES:
        return None
    try:
        return held[0] if text.endswith(held[0].text) else None
    except KeyError:                        # a placeholder the parameters lack
        return None


def run_refusal(output: str, run_messages: Sequence[Message]) -> str:
    """What a page shows over its form of a `spine` run that failed (actions.run_spine's output
    and messages): an output of one line that ends with the run's one coded message (the core's
    refusal: `restore failed: <why>`, `config error: <why>`) is that message in the request's
    language (core_text); any other output is shown as it is, stripped ("" for none)."""
    shown = output.strip()
    if "\n" in shown:
        return shown
    return core_text(coded(shown, *run_messages))


def template_context() -> dict[str, str]:
    """What every template of a request gets besides the global t(): its language, and where
    the switcher returns to: this page's path (no query: the page reflects no request value,
    and a one-shot notice of the query is not shown again), or the start for a page that a POST
    showed (a GET there would not find it)."""
    request = flask.request
    return {"lang": current_language(), "here": request.path if request.method == "GET" else "/"}


def _local_target(target: str) -> str:
    """`target` when it is a path of this app, else "/": no other host (//host, or /\\host and a
    path with a tab or line break, which browsers turn into //host) and no scheme."""
    if (not target.startswith("/") or target.startswith("//") or "\\" in target
            or any(ord(char) < 0x20 or ord(char) == 0x7f for char in target)):
        return "/"
    return target


@bp.post("/language", endpoint="switch")
def switch():
    # The form of the sidebar: the language and the page it was sent from, where it returns.
    lang = flask.request.form.get("lang")
    if lang not in LANGUAGES:
        flask.abort(400)
    response = flask.redirect(_local_target(flask.request.form.get("next", "/")), code=303)
    response.set_cookie(language_cookie(app_state().instance), lang, max_age=COOKIE_MAX_AGE,
                        path="/", httponly=True, samesite="Strict")
    return response
