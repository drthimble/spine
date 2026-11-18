"""The settings' page Processing ("verarbeitung"): the area list (AREAS_FILE, the card Areas), and
the language model ([enrich]) with the app's batch size ([app] enrich_batch) in one form.

The form writes both in one change of spine.toml; the batch size only where it differs from what
the file says (so a first save adds no [app] for the default, and a broken enrich_batch is
repaired). A form whose address, model and language are as the page showed them, without a key
typed in, leaves [enrich] as written: it writes the batch size and, with an [enrich], takes a key
file placed by hand. An area file written by hand into [enrich] stays until the form's box
"Use areas from areas.txt" is ticked. Saving a new language model (a new [enrich], another
base_url or model) takes the old model's ways to turn thinking off out of extra_body and starts
its "Check" by itself (`?checking=enrich`; `?unchecked=enrich` while a job runs or a short
action holds the runner, Runner.hold). Every save of the language model sets up the home wiki as
well (home_wiki.ensure_home_wiki), as the start does; a message of it, or an error it raises,
goes into the log, the card says so (`&error=home`). Its set-up holds the runner too: while a
job runs or another short action holds it, the card says the wiki comes later
(`&error=homelater`)."""
from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

import flask

from spine.enrich.areas import AreaListError, load_areas
from spine.enrich.thinking import strip_ways
from spine.errtext import os_reason
from spine_app.actions import Busy
from spine_app.app_table import DEFAULT_ENRICH_BATCH, MAX_ENRICH_BATCH
from spine_app.config_edit import ConfigRejected, keep_only, write_secret, write_text_file
from spine_app.home_wiki import ensure_home_wiki
from spine_app.i18n import text_key
from spine_app.instance import Instance
from spine_app.queries.settings import (AREAS_FILE, ENRICH_KEY_NAME, GERMAN, named_file_is_set,
                                        non_empty_file, read_settings, thinking_ways)
from spine_app.thinking import check_enrich_plan
from spine_app.web.language import t
from spine_app.web.run_panel import start_job
from spine_app.web.settings import (ENRICH_CHECK_TITLE, Refusal, _edit, _secret_not_kept,
                                    form_values, render, saved)
from spine_app.web.state import app_state

bp = flask.Blueprint("verarbeitung", __name__)


@bp.get("/settings/verarbeitung")
def page():
    return render(part="verarbeitung")

log = logging.getLogger(__name__)

# The key of why the language model cannot be saved yet (its text names AREAS_FILE: _areas_missing).
NO_AREAS = text_key("settings.verarbeitung.errors.no_areas")
_DIGITS = re.compile(r"[0-9]+")


def page_context(view, refusal: Refusal | None) -> dict:
    """What settings.html needs of this part: the values of its forms (the area list, the
    language model with the batch size), a refused one's inputs in their place (form_values)."""
    enrich = view.enrich
    return dict(areas_file=AREAS_FILE, key_name=ENRICH_KEY_NAME, german=GERMAN,
                max_batch=MAX_ENRICH_BATCH,
                areas_form=form_values(refusal, "areas", "areas", dict(areas=view.areas_text)),
                enrich_form=form_values(refusal, "enrich", "enrich", dict(
                    base_url=enrich.base_url if enrich else "",
                    model=enrich.model if enrich else "",
                    language=enrich.language if enrich else GERMAN,
                    enrich_batch=view.batch, own_areas=False)),
                area_error=area_message(view.area_error),
                area_warnings=[text for text in map(area_message, view.area_warnings) if text])


# The core's messages on the wikis' area lists (spine.enrich.areas.read_effective_areas), in the
# page's language for the Areas card: a list that cannot be read or is invalid, with the core's
# reason as it is. That a wiki has no working copy the wiki's own row says ("Next: …"): no
# message here.
_AREA_SINK = re.compile(r"sink '(?P<name>[^']*)': (?P<rest>.*)", re.S)
_AREA_UNREADABLE = re.compile(r"its area list (?P<file>\S+) cannot be read \((?P<why>.*)\)"
                              r"(?P<out>; its areas are left out)?", re.S)
_AREA_INVALID = re.compile(r"its area list (?P<file>\S+) is invalid: (?P<why>.*?)"
                           r"(?P<out>; its areas are left out)?", re.S)
_AREA_NO_COPY = "no working copy (run spine wiki init); its areas are left out"
# The own list ([enrich] areas) that cannot be read or is invalid.
_OWN_UNREADABLE = re.compile(r"the \[enrich\] area list (?P<file>'.*') cannot be read "
                             r"\((?P<why>.*)\)", re.S)
_OWN_INVALID = re.compile(r"the \[enrich\] area list is invalid: (?P<why>.*)", re.S)
# A wiki's list as the card says it, without and with its areas left out.
_AREA_TEXTS = (
    (_AREA_UNREADABLE, text_key("settings.verarbeitung.area_messages.wiki_unreadable"),
     text_key("settings.verarbeitung.area_messages.wiki_unreadable_left_out")),
    (_AREA_INVALID, text_key("settings.verarbeitung.area_messages.wiki_invalid"),
     text_key("settings.verarbeitung.area_messages.wiki_invalid_left_out")))


def area_message(message: str | None) -> str | None:
    """`message`, a warning or the error of the core on the area lists, as the Areas card shows
    it: in the page's language where the core's wording is known, None for one the wiki's row
    says already (no working copy), any other as it is."""
    own = _OWN_UNREADABLE.fullmatch(message or "")
    if own is not None:
        return t("settings.verarbeitung.area_messages.own_unreadable", file=own["file"],
                 why=own["why"])
    own = _OWN_INVALID.fullmatch(message or "")
    if own is not None:
        return t("settings.verarbeitung.area_messages.own_invalid", why=own["why"])
    sink = _AREA_SINK.fullmatch(message or "")
    if sink is None:
        return message
    name, rest = sink["name"], sink["rest"]
    if rest == _AREA_NO_COPY:
        return None
    for pattern, says, says_left_out in _AREA_TEXTS:
        known = pattern.fullmatch(rest)
        if known is not None:
            return t(says_left_out if known["out"] else says, name=name, file=known["file"],
                     why=known["why"])
    return message


@bp.post("/settings/areas")
def save_areas():
    given = flask.request.form.get("areas", "")
    text = given.replace("\r\n", "\n").replace("\r", "\n")     # a textarea sends CRLF
    if text and not text.endswith("\n"):
        text += "\n"
    folder = app_state().config_path.parent
    try:
        problem = _area_problem(folder, text)
        if problem is None:
            write_text_file(folder / AREAS_FILE, text)
    except OSError as exc:
        return render(422, "areas", t("settings.verarbeitung.errors.not_written",
                                      reason=os_reason(exc)), areas=given)
    if problem is not None:
        return render(422, "areas", t("settings.verarbeitung.errors.invalid", problem=problem),
                      field="areas", areas=given)
    return saved("areas")


@bp.post("/settings/enrich")
def save_enrich():
    form = flask.request.form
    base_url, model = form.get("base_url", "").strip(), form.get("model", "").strip()
    api_key = form.get("api_key", "").strip()       # never logged, never shown again
    given_batch = form.get("enrich_batch", "")
    # The inputs for a refusal: never the key, nor a URL that may hold a password.
    own_areas = "own_areas" in form     # the box beside an area file written by hand
    kept = dict(base_url="" if "@" in base_url else base_url, model=model,
                language=form.get("language", ""), enrich_batch=given_batch,
                own_areas=own_areas)

    def refused(message: str, field: str = "") -> tuple[str, int]:
        return render(422, "enrich", _secret_not_kept(message, api_key, "key"),
                      field=field, **kept)

    batch = _batch(given_batch)
    if batch is None:
        return refused(t("settings.verarbeitung.errors.batch", max=MAX_ENRICH_BATCH),
                       "enrich_batch")
    instance = app_state().instance
    language = form.get("language", "").strip() or GERMAN
    view = read_settings(instance)          # what the page showed of [enrich]
    shown = view.enrich
    unchanged = not api_key and not own_areas and (base_url, model, language) == (
        (shown.base_url, shown.model, shown.language) if shown else ("", "", GERMAN))
    keep_areas = view.areas_elsewhere is not None and not own_areas
    problem = None if unchanged or keep_areas else _areas_missing(instance.config_path.parent)
    if problem is not None:
        return refused(problem)
    change = _EnrichChange(instance, base_url, model, language, bool(api_key), batch,
                           batch_only=unchanged, keep_areas=keep_areas)
    response = _edit("enrich", change, kept, typed=api_key, what="key")
    if response is not None:
        return response
    if not change.has_enrich:
        return saved("enrich")              # the batch size alone, without a language model
    if api_key:
        try:
            write_secret(instance, ENRICH_KEY_NAME, api_key)
        except OSError as exc:
            return refused(t("settings.secret.key_not_saved", reason=os_reason(exc)))
    home_error = _set_up_home_wiki(instance.config_path)
    if not change.new_model:
        return saved("enrich", error=home_error)
    # "Check" by itself, once spine.toml and the key are written: it finds what turns the new
    # model's thinking off and writes it.
    code = start_job(t(ENRICH_CHECK_TITLE), check_enrich_plan(instance.config_path))
    if code in ("busy", "held"):
        return saved("enrich", "unchecked", error=home_error)
    if code == "log":
        return saved("enrich", error="log")
    return saved("enrich", "checking", error=home_error)


@bp.post("/settings/enrich/remove")
def remove_enrich():
    return _edit("enrich", lambda doc: doc.pop("enrich", None), {}) or saved("enrich", "removed")


def _batch(given: str) -> int | None:
    """The batch size the form sent, or None when it is no whole number from 1 to
    MAX_ENRICH_BATCH."""
    digits = given.strip()
    # A long string of digits is out of range anyway (and int() refuses a very long one).
    batch = int(digits) if _DIGITS.fullmatch(digits) and len(digits) <= 6 else 0
    return batch if 1 <= batch <= MAX_ENRICH_BATCH else None


def _set_batch(doc, batch: int) -> None:
    """[app] enrich_batch = `batch` in the document of spine.toml, unless it says so already
    (absent: DEFAULT_ENRICH_BATCH, so the default adds no [app])."""
    app = doc.get("app")
    if app is None:
        if batch != DEFAULT_ENRICH_BATCH:
            doc["app"] = {"enrich_batch": batch}
    elif not isinstance(app, dict):
        raise ConfigRejected("[app] must be a table")
    else:
        written = app.get("enrich_batch", DEFAULT_ENRICH_BATCH)
        if type(written) is not int or written != batch:     # 25.0 and true are no batch size
            app["enrich_batch"] = batch


class _EnrichChange:
    """The change of save_enrich to the document of spine.toml: [app] enrich_batch (_set_batch),
    and [enrich] with the form's base_url, model and language and the area file AREAS_FILE (other
    keys, by hand, stay as they are; `keep_areas` keeps an area file written by hand), and its
    api_key_file once a key was typed in (`typed`) or the form's key file was placed by hand.
    `batch_only` (the model's fields as the page showed them) leaves [enrich] as written but for
    that key file, and a missing one out. Once applied, `has_enrich` says the document has
    [enrich], `new_model` that it is new or names another base_url or model (whose ways to turn
    thinking off then go, _strip_ways)."""

    def __init__(self, instance: Instance, base_url: str, model: str, language: str,
                 typed: bool, batch: int, *, batch_only: bool, keep_areas: bool) -> None:
        self._instance = instance
        self._values = {"base_url": base_url, "model": model, "language": language,
                        **({} if keep_areas else {"areas": AREAS_FILE})}
        self._typed = typed
        self._batch = batch
        self._batch_only = batch_only
        self.new_model = False
        self.has_enrich = True

    def __call__(self, doc) -> None:
        values = self._values
        _set_batch(doc, self._batch)
        enrich = doc.get("enrich")
        if enrich is None and self._batch_only:
            self.has_enrich = False
            return
        if enrich is None:
            doc["enrich"] = values
            enrich = doc["enrich"]
            self.new_model = True
        elif not isinstance(enrich, dict):
            raise ConfigRejected("[enrich] must be a table")
        elif not self._batch_only:
            written = enrich.unwrap()
            if (written.get("base_url"), written.get("model")) != (values["base_url"],
                                                                   values["model"]):
                self.new_model = True
                _strip_ways(enrich, self._instance.config_path.parent)
            enrich.update(values)       # other keys (by hand) stay as they are
        key_file = f"secrets/{ENRICH_KEY_NAME}"
        if self._typed:
            enrich.pop("api_key_env", None)
            enrich["api_key_file"] = key_file
        elif ("api_key_env" not in enrich
              and not named_file_is_set(enrich.get("api_key_file"),
                                        self._instance.config_path.parent)
              and non_empty_file(self._instance.secrets_dir / ENRICH_KEY_NAME)):
            enrich["api_key_file"] = key_file       # a key file placed by hand


def _areas_missing(config_dir: Path) -> str | None:
    """Why the language model cannot be saved yet, or None: the core refuses [enrich] without a
    valid area file AREAS_FILE (NO_AREAS, with the reason of one it refuses)."""
    try:
        load_areas(config_dir / AREAS_FILE)
    except FileNotFoundError:
        return t(NO_AREAS, file=AREAS_FILE)
    except (OSError, UnicodeDecodeError, AreaListError) as exc:
        return f"{t(NO_AREAS, file=AREAS_FILE)} ({exc})"
    return None


def _set_up_home_wiki(config_path: Path) -> str:
    """Set up the home wiki, as at the start: with [enrich] there are summaries, and that is
    their home. "" once done, else an ERRORS code: "home" when it cannot be set up, its message
    (or an unforeseen error) in the log, as the address carries only a code; "homelater" while
    a job runs or another short action holds the runner, as its `spine wiki init` holds it
    (Runner.hold), left to the next save or start. The model is saved all the same."""
    try:
        with app_state().runner.hold("home wiki"):
            home = ensure_home_wiki(config_path)
    except Busy:
        return "homelater"
    except Exception:
        log.exception("cannot set up the home wiki")
        return "home"
    if home is not None:
        log.warning("%s", home)
        return "home"
    return ""


def _strip_ways(enrich, config_dir: Path) -> None:
    """Take the ways to turn thinking off out of extra_body of `enrich` (a table of edit_config's
    document, of the spine.toml in `config_dir`), as strip_ways does: they were set for the old
    model and can trouble the new one (a server in the OpenAI style refuses an unknown
    chat_template_kwargs). The other keys stay, layout and comments too; an extra_body this
    empties goes, one that is no table stays for the core to refuse. A list of ways that cannot
    be read is a ConfigRejected "[enrich] thinking_off: <path>: <reason>": the old model's way
    would stay."""
    extra_body = enrich.get("extra_body")
    if not isinstance(extra_body, dict):
        return
    try:
        ways = thinking_ways(enrich.unwrap(), config_dir)
    except ValueError as exc:
        raise ConfigRejected(f"[enrich] thinking_off: {exc}") from None
    written = extra_body.unwrap()
    kept = strip_ways(written, ways)
    if written and not kept:
        del enrich["extra_body"]
    else:
        keep_only(extra_body, kept)


def _area_problem(folder: Path, text: str) -> str | None:
    """What the core's load_areas finds wrong with `text` as an area file, or None: checked on a
    temporary file in `folder` (the instance's), removed again. The message names the line, not
    the temporary file. OSError (writing it) goes to the caller."""
    fd, name = tempfile.mkstemp(dir=folder, prefix=f".{AREAS_FILE}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        load_areas(name)
    except AreaListError as exc:
        detail = str(exc).removeprefix(f"{name}:")
        return (t("settings.verarbeitung.errors.line", detail=detail) if detail[:1].isdigit()
                else detail.strip())
    finally:
        Path(name).unlink(missing_ok=True)
    return None
