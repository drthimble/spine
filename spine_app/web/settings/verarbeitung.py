"""The settings' processing: the area list (AREAS_FILE, the card "Bereiche"), the language model
([enrich]) and the app's batch size ([app] enrich_batch, in the language model's card).

Saving a new language model (a new [enrich], another base_url or model) takes the old model's ways
to turn thinking off out of extra_body and starts its "Prüfen" by itself (`?checking=enrich`;
`?unchecked=enrich` while a job runs). Every save of the language model sets up the home wiki as
well (home_wiki.ensure_home_wiki), as the start does; a message of it, or an error it raises, goes
into the log, the card says so (`&error=home`)."""
from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

import flask

from spine.enrich.areas import AreaListError, load_areas
from spine.enrich.thinking import strip_ways
from spine_app.app_table import MAX_ENRICH_BATCH
from spine_app.config_edit import ConfigRejected, keep_only, write_secret, write_text_file
from spine_app.home_wiki import ensure_home_wiki
from spine_app.instance import Instance
from spine_app.queries.settings import (AREAS_FILE, ENRICH_KEY_NAME, GERMAN, named_file_is_set,
                                        non_empty_file, thinking_ways)
from spine_app.thinking import check_enrich_plan
from spine_app.web.run_panel import start_job
from spine_app.web.settings import (ENRICH_CHECK_TITLE, Refusal, _edit, _secret_not_kept, bp,
                                    form_values, render, saved)
from spine_app.web.state import app_state

log = logging.getLogger(__name__)

NO_AREAS = ("Zuerst die Bereiche speichern (Abschnitt „Bereiche“): Ohne gültige Bereichsdatei "
            f"{AREAS_FILE} lehnt der Kern das Sprachmodell ab.")
_DIGITS = re.compile(r"[0-9]+")


def page_context(view, refusal: Refusal | None) -> dict:
    """What settings.html needs of this part: the values of its forms (the area list, the
    language model, the batch size), a refused one's inputs in their place (form_values)."""
    enrich = view.enrich
    return dict(areas_file=AREAS_FILE, key_name=ENRICH_KEY_NAME, german=GERMAN,
                max_batch=MAX_ENRICH_BATCH,
                areas_form=form_values(refusal, "areas", "areas", dict(areas=view.areas_text)),
                enrich_form=form_values(refusal, "enrich", "enrich", dict(
                    base_url=enrich.base_url if enrich else "",
                    model=enrich.model if enrich else "",
                    language=enrich.language if enrich else GERMAN)),
                batch_form=form_values(refusal, "app", "app", dict(enrich_batch=view.batch)),
                area_error=area_message(view.area_error),
                area_warnings=[text for text in map(area_message, view.area_warnings) if text])


# The core's messages on the wikis' area lists (spine.wiring.read_effective_areas), in German for
# the card "Bereiche": a list that cannot be read or is invalid, with the core's reason as it is.
# That a wiki has no working copy the wiki's own row says ("Als Nächstes: …"): no message here.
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


def area_message(message: str | None) -> str | None:
    """`message`, a warning or the error of the core on the area lists, as the card "Bereiche"
    shows it: in German where the core's wording is known, None for one the wiki's row says
    already (no working copy), any other as it is."""
    own = _OWN_UNREADABLE.fullmatch(message or "")
    if own is not None:
        return f"Die eigene Bereichsliste ({own['file']}) lässt sich nicht lesen ({own['why']})."
    own = _OWN_INVALID.fullmatch(message or "")
    if own is not None:
        return f"Die eigene Bereichsliste ist ungültig: {own['why']}."
    sink = _AREA_SINK.fullmatch(message or "")
    if sink is None:
        return message
    name, rest = sink["name"], sink["rest"]
    if rest == _AREA_NO_COPY:
        return None
    for pattern, says in ((_AREA_UNREADABLE, "lässt sich nicht lesen ({why})"),
                          (_AREA_INVALID, "ist ungültig: {why}")):
        known = pattern.fullmatch(rest)
        if known is not None:
            end = "; ihre Bereiche fehlen in der Liste." if known["out"] else "."
            return (f"Die Bereichsliste der Wiki „{name}“ ({known['file']}) "
                    f"{says.format(why=known['why'])}{end}")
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
        return render(422, "areas", f"Die Bereiche lassen sich nicht speichern: "
                                    f"{exc.strerror or exc}", areas=given)
    if problem is not None:
        return render(422, "areas", f"Die Bereiche lassen sich so nicht speichern: {problem}",
                      field="areas", areas=given)
    return saved("areas")


@bp.post("/settings/enrich")
def save_enrich():
    form = flask.request.form
    base_url, model = form.get("base_url", "").strip(), form.get("model", "").strip()
    api_key = form.get("api_key", "").strip()       # never logged, never shown again
    # The inputs for a refusal: never the key, nor a URL that may hold a password.
    kept = dict(base_url="" if "@" in base_url else base_url, model=model,
                language=form.get("language", ""))

    def refused(message: str) -> tuple[str, int]:
        return render(422, "enrich", _secret_not_kept(message, api_key, "Schlüssel"), **kept)

    instance = app_state().instance
    problem = _areas_missing(instance.config_path.parent)
    if problem is not None:
        return refused(problem)
    change = _EnrichChange(instance, base_url, model,
                           form.get("language", "").strip() or GERMAN, bool(api_key))
    response = _edit("enrich", change, kept, typed=api_key, what="Schlüssel")
    if response is not None:
        return response
    if api_key:
        try:
            write_secret(instance, ENRICH_KEY_NAME, api_key)
        except OSError as exc:
            return refused(f"Der Schlüssel lässt sich nicht speichern: {exc.strerror or exc}")
    home_error = _set_up_home_wiki(instance.config_path)
    if not change.new_model:
        return saved("enrich", error=home_error)
    # "Prüfen" by itself, once spine.toml and the key are written: it finds what turns the new
    # model's thinking off and writes it.
    code = start_job(ENRICH_CHECK_TITLE, check_enrich_plan(instance.config_path))
    if code == "busy":
        return saved("enrich", "unchecked", error=home_error)
    if code == "log":
        return saved("enrich", error="log")
    return saved("enrich", "checking", error=home_error)


@bp.post("/settings/enrich/remove")
def remove_enrich():
    return _edit("enrich", lambda doc: doc.pop("enrich", None), {}) or saved("enrich", "removed")


@bp.post("/settings/app")
def save_app():
    given = flask.request.form.get("enrich_batch", "")
    digits = given.strip()
    # A long string of digits is out of range anyway (and int() refuses a very long one).
    batch = int(digits) if _DIGITS.fullmatch(digits) and len(digits) <= 6 else 0
    if not 1 <= batch <= MAX_ENRICH_BATCH:
        return render(422, "app", f"Bitte eine ganze Zahl von 1 bis {MAX_ENRICH_BATCH} "
                                  f"angeben.", at="app", field="enrich_batch", enrich_batch=given)

    def change(doc) -> None:
        app = doc.get("app")
        if app is None:
            doc["app"] = {"enrich_batch": batch}
        elif isinstance(app, dict):
            app["enrich_batch"] = batch
        else:
            raise ConfigRejected("[app] must be a table")

    return _edit("app", change, {"enrich_batch": given}, at="app") or saved("app")


class _EnrichChange:
    """The change of save_enrich to the document of spine.toml: [enrich] with the form's
    base_url, model and language and the area file AREAS_FILE (other keys, by hand, stay as they
    are), and its api_key_file once a key was typed in (`typed`) or the form's key file was placed
    by hand. `new_model` once applied: [enrich] is new, or names another base_url or model (whose
    ways to turn thinking off then go, _strip_ways)."""

    def __init__(self, instance: Instance, base_url: str, model: str, language: str,
                 typed: bool) -> None:
        self._instance = instance
        self._values = {"base_url": base_url, "model": model, "language": language,
                        "areas": AREAS_FILE}
        self._typed = typed
        self.new_model = False

    def __call__(self, doc) -> None:
        values = self._values
        enrich = doc.get("enrich")
        if enrich is None:
            doc["enrich"] = values
            enrich = doc["enrich"]
            self.new_model = True
        elif not isinstance(enrich, dict):
            raise ConfigRejected("[enrich] must be a table")
        else:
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
        return NO_AREAS
    except (OSError, UnicodeDecodeError, AreaListError) as exc:
        return f"{NO_AREAS} ({exc})"
    return None


def _set_up_home_wiki(config_path: Path) -> str:
    """Set up the home wiki, as at the start: with [enrich] there are summaries, and that is
    their home. "" once done, else the ERRORS code "home": its message (or an unforeseen error)
    goes into the log, as the address carries only a code; the model is saved all the same."""
    try:
        home = ensure_home_wiki(config_path)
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
        return f"Zeile {detail}" if detail[:1].isdigit() else detail.strip()
    finally:
        Path(name).unlink(missing_ok=True)
    return None
