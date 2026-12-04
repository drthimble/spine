"""The settings' page Processing: the tag list (TAGS_FILE, the card Tags), and
the language model ([enrich]) with the app's batch size ([app] enrich_batch) in one form.

The form writes both in one change of spine.toml; the batch size only where it differs from what
the file says (so a first save adds no [app] for the default, and a broken enrich_batch is
repaired). The form has no language: the language of the summaries ([enrich] language) is chosen
at the home wiki (sinks.save_summary_language), and the form leaves it as written. A form whose
address and model are as the page showed them, without a key typed in, leaves [enrich] as
written: it writes the batch size and, with an [enrich], takes a key file placed by hand. Its
fold "Advanced" holds the token limits (TOKEN_KEYS: max_output_tokens, max_input_tokens, whole
numbers) and the sampling parameters (SAMPLING_KEYS: temperature, top_p, ...): an empty field
takes the key out of [enrich], so the core's default (the server's, for sampling) holds; a field
the request lacks leaves its key as written, a number is written as one (a comma taken for the
point), the core checks its range. A tag
file written by hand into [enrich] stays until the form's box "Use tags from tags.txt" is
ticked. Saving a new language model (a new [enrich], another
base_url or model) takes the old model's ways to turn thinking off out of extra_body and starts
its "Check" by itself (`?checking=enrich`; `?unchecked=enrich` while a job runs or a short
action holds the runner, Runner.hold). Every save of the language model sets up the home wiki as
well (home_wiki.ensure_home_wiki), as the start does; a message of it, or an error it raises,
goes into the log, the card says so (`&error=home`); without a top-level author it says the
wiki waits for one (`&error=homeauthor`; saving the author sets it up: sinks.save_author). Its
set-up holds the runner too: while a job runs or another short action holds it, the card says
the wiki comes later (`&error=homelater`).

Below the cards, with [enrich] alone, the folded card "Redo every summary" links its
confirmation page (GET /settings/redo, redo.html): what the job costs and does, as the instance
has it (queries.redo.read_redo), and the choice of the basis, the previous summary (preselected)
or the chat alone. Its button (POST /settings/redo) starts one job (actions.redo_plan) with the
time of the click as `wiki rewrite --since`, and goes to the run panel (`#run`); a start refused
(a running job, a short action holding the runner, a basis the page does not offer, no [enrich],
no chat) is the page again with why (422). The card is no card of PARTS: it never opens by
itself, and the page's way back leads to its anchor."""
from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import flask

from spine.config import SAMPLING_KEYS, STRICT_SAMPLING
from spine.enrich.tags import TagListError, load_tags
from spine.enrich.thinking import strip_ways
from spine.errtext import os_reason
from spine.messages import Message, coded
from spine_app.actions import ActionError, Busy, redo_plan
from spine_app.app_table import DEFAULT_ENRICH_BATCH, MAX_ENRICH_BATCH
from spine_app.config_edit import (ConfigRejected, app_table, keep_only, write_secret,
                                   write_text_file)
from spine_app.home_wiki import AUTHOR_MISSING, ensure_home_wiki
from spine_app.i18n import text_key
from spine_app.instance import Instance
from spine_app.queries.redo import RedoView, read_redo
from spine_app.queries.settings import (ENRICH_KEY_NAME, TAGS_FILE, TOKEN_DEFAULTS, TOKEN_KEYS,
                                        masked_url, read_settings, thinking_ways)
from spine_app.thinking import check_enrich_plan
from spine_app.web.language import t
from spine_app.web.run_panel import job_error, page_run, start_job
from spine_app.web.settings import (ENRICH_CHECK_TITLE, Refusal, _edit, _secret_not_kept,
                                    form_values, name_secret, render, saved)
from spine_app.web.state import app_state

bp = flask.Blueprint("processing", __name__)


@bp.get("/settings/processing")
def page():
    return render(part="processing")

log = logging.getLogger(__name__)

# The key of why the language model cannot be saved yet (its text names TAGS_FILE: _tags_missing).
NO_TAGS = text_key("settings.processing.errors.no_tags")
_DIGITS = re.compile(r"[0-9]+")
# The fields of the row "Strict" of the sampling table: [enrich.strict] (spine.config
# STRICT_SAMPLING).
STRICT_PREFIX = "strict_"
STRICT_FIELDS = tuple(STRICT_PREFIX + key for key in SAMPLING_KEYS)
# The fields of the fold "Advanced", in its order: the token limits, then the sampling table
# (the row "Standard", [enrich], then the row "Strict").
ADVANCED_KEYS = (*TOKEN_KEYS, *SAMPLING_KEYS, *STRICT_FIELDS)
# A number of a sampling field: an integer for top_k, else a decimal (a comma taken for the
# point), no exponent, no sign but a leading minus.
_INTEGER = re.compile(r"-?[0-9]{1,6}")
_DECIMAL = re.compile(r"-?[0-9]{1,6}(?:\.[0-9]{1,12})?|-?\.[0-9]{1,12}")


def page_context(view, refusal: Refusal | None) -> dict:
    """What settings.html needs of this part: the values of its forms (the tag list, the
    language model with the batch size), a refused one's inputs in their place (form_values)."""
    enrich = view.enrich
    advanced = _advanced_written(enrich)
    enrich_form = form_values(refusal, "enrich", "enrich", dict(
        base_url=enrich.base_url if enrich else "",
        model=enrich.model if enrich else "",
        enrich_batch=view.batch, own_tags=False,
        **{key: _shown_number(advanced.get(key)) for key in ADVANCED_KEYS}))
    # "Advanced" stands open while one of its fields is set or refused.
    advanced_open = any(getattr(enrich_form, key) for key in ADVANCED_KEYS) or bool(
        enrich_form.refusal and enrich_form.refusal.field in ADVANCED_KEYS)
    return dict(tags_file=TAGS_FILE, key_name=ENRICH_KEY_NAME, max_batch=MAX_ENRICH_BATCH,
                sampling_keys=SAMPLING_KEYS, token_defaults=TOKEN_DEFAULTS,
                strict_prefix=STRICT_PREFIX,
                strict_defaults={key: _shown_number(value)
                                 for key, value in STRICT_SAMPLING.items()},
                advanced_open=advanced_open,
                tags_form=form_values(refusal, "tags", "tags", dict(tags=view.tags_text)),
                enrich_form=enrich_form,
                tag_error=tag_message(view.tag_error),
                tag_warnings=[text for text in map(tag_message, view.tag_warnings) if text])


def _advanced_written(enrich) -> dict:
    """The keys of the fold "Advanced" (ADVANCED_KEYS) that `enrich` (an EnrichForm; None: no
    [enrich]) sets, as written."""
    if enrich is None:
        return {}
    return {**(enrich.tokens or {}), **(enrich.sampling or {}),
            **{STRICT_PREFIX + key: value for key, value in (enrich.strict or {}).items()}}


def _shown_number(value) -> str:
    """A sampling parameter as its field shows it: "" when unset, else as written (an integer as
    one, 0.7 as 0.7); a value written by hand that is no number as it stands, for the core to
    refuse."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value)) if abs(value) < 1e15 else repr(value)
    return str(value)


# The core's message on a tag list that its row in the Tags card says already: a wiki without
# its working copy ("Next: …" in the wiki's own row).
_TAG_NO_COPY = "tags.sink.no_copy"


def tag_message(message: Message | None) -> str | None:
    """`message`, a warning or the error of the core on the tag lists (EffectiveTags, coded),
    as the Tags card shows it in the page's language: its code's text (core.<code>) with the
    core's reason as it is, as a sentence; None for none, and for one the wiki's row says
    already (no working copy)."""
    if message is None or message.code == _TAG_NO_COPY:
        return None
    return t("settings.processing.tag_messages.sentence",
             message=t(f"core.{message.code}", **message.params))


@bp.post("/settings/tags")
def save_tags():
    given = flask.request.form.get("tags", "")
    text = given.replace("\r\n", "\n").replace("\r", "\n")     # a textarea sends CRLF
    if text and not text.endswith("\n"):
        text += "\n"
    folder = app_state().config_path.parent
    try:
        problem = _tag_problem(folder, text)
        if problem is None:
            write_text_file(folder / TAGS_FILE, text)
    except OSError as exc:
        return render(422, "tags", t("settings.processing.errors.not_written",
                                     reason=os_reason(exc)), tags=given)
    if problem is not None:
        return render(422, "tags", t("settings.processing.errors.invalid", problem=problem),
                      field="tags", tags=given)
    return saved("tags")


@bp.post("/settings/enrich")
def save_enrich():
    form = flask.request.form
    base_url, model = form.get("base_url", "").strip(), form.get("model", "").strip()
    api_key = form.get("api_key", "").strip()       # never logged, never shown again
    given_batch = form.get("enrich_batch", "")
    # The inputs for a refusal: never the key, nor a URL that may hold a password.
    own_tags = "own_tags" in form     # the box beside a tag file written by hand
    given_advanced = {key: form[key].strip() for key in ADVANCED_KEYS if key in form}
    kept = dict(base_url=masked_url(base_url), model=model,
                enrich_batch=given_batch, own_tags=own_tags, **given_advanced)

    def refused(message: str, field: str = "") -> tuple[str, int]:
        return render(422, "enrich", _secret_not_kept(message, api_key, "key"),
                      field=field, **kept)

    batch = _batch(given_batch)
    if batch is None:
        return refused(t("settings.processing.errors.batch", max=MAX_ENRICH_BATCH),
                       "enrich_batch")
    advanced = {}
    for key, given in given_advanced.items():
        value = _advanced_value(key, given)
        if value is False:
            base = key.removeprefix(STRICT_PREFIX)
            strict = key in STRICT_FIELDS
            if key in TOKEN_KEYS:
                message = t("settings.processing.errors.tokens_integer", key=key)
            elif base == "top_k":
                message = (t("settings.processing.errors.strict_integer", key=base) if strict
                           else t("settings.processing.errors.sampling_integer", key=base))
            else:
                message = (t("settings.processing.errors.strict_number", key=base) if strict
                           else t("settings.processing.errors.sampling_number", key=base))
            return refused(message, key)
        advanced[key] = value
    instance = app_state().instance
    view = read_settings(instance)          # what the page showed of [enrich]
    shown = view.enrich
    shown_advanced = _advanced_written(shown)
    unchanged = not api_key and not own_tags and (base_url, model) == (
        (shown.base_url, shown.model) if shown else ("", "")) and all(
        _same(shown_advanced.get(key), value) for key, value in advanced.items())
    keep_tags = view.tags_elsewhere is not None and not own_tags
    problem = None if unchanged or keep_tags else _tags_missing(instance.config_path.parent)
    if problem is not None:
        return refused(problem)
    change = _EnrichChange(instance, base_url, model, bool(api_key), batch, advanced,
                           batch_only=unchanged, keep_tags=keep_tags)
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
    home_error = set_up_home_wiki(instance.config_path)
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


def _advanced_value(key: str, given: str):
    """The value of the field `key` of "Advanced" the form sent (`given`, stripped): None when
    empty (the key goes, the default holds), an int for a token limit (digits only) and top_k,
    else a float (a comma taken for the point); False when it is no such number. The range is
    the core's to check."""
    if not given:
        return None
    if key in TOKEN_KEYS:
        return int(given) if _DIGITS.fullmatch(given) and len(given) <= 9 else False
    if key.removeprefix(STRICT_PREFIX) == "top_k":
        return int(given) if _INTEGER.fullmatch(given) else False
    text = given.replace(",", ".")
    return float(text) if _DECIMAL.fullmatch(text) else False


def _same(written, value) -> bool:
    """Whether a key of "Advanced" as written (None: unset) is the form's `value` (None:
    empty): 1 and 1.0 are the same, a bool is no number."""
    if written is None or value is None:
        return written is None and value is None
    return type(written) in (int, float) and written == value


def _set_batch(doc, batch: int) -> None:
    """[app] enrich_batch = `batch` in the document of spine.toml, unless it says so already
    (absent: DEFAULT_ENRICH_BATCH, so the default adds no [app])."""
    app = app_table(doc, create=batch != DEFAULT_ENRICH_BATCH)
    if app is None:
        return
    written = app.get("enrich_batch", DEFAULT_ENRICH_BATCH)
    if type(written) is not int or written != batch:     # 25.0 and true are no batch size
        app["enrich_batch"] = batch


class _EnrichChange:
    """The change of save_enrich to the document of spine.toml: [app] enrich_batch (_set_batch),
    and [enrich] with the form's base_url and model and the tag file TAGS_FILE (other keys stay
    as they are: language, chosen at the home wiki, and those by hand; `keep_tags` keeps a tag
    file written by hand), and its api_key_file once a key was typed in (`typed`) or the form's
    key file was placed by hand, and the keys of "Advanced" in `advanced` (a key the form sent:
    None takes it out, else its value).
    `batch_only` (the model's fields as the page showed them) leaves [enrich] as written but for
    that key file, and a missing one out. Once applied, `has_enrich` says the document has
    [enrich], `new_model` that it is new or names another base_url or model (whose ways to turn
    thinking off then go, _strip_ways)."""

    def __init__(self, instance: Instance, base_url: str, model: str, typed: bool, batch: int,
                 advanced: dict, *, batch_only: bool, keep_tags: bool) -> None:
        self._instance = instance
        self._advanced = advanced
        self._values = {"base_url": base_url, "model": model,
                        **({} if keep_tags else {"tags": TAGS_FILE})}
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
            raise ConfigRejected.coded("config.enrich_not_table")
        elif not self._batch_only:
            written = enrich.unwrap()
            if (written.get("base_url"), written.get("model")) != (values["base_url"],
                                                                   values["model"]):
                self.new_model = True
                _strip_ways(enrich, self._instance.config_path.parent)
            enrich.update(values)       # other keys (by hand) stay as they are
        if not self._batch_only:
            strict = {key.removeprefix(STRICT_PREFIX): value
                      for key, value in self._advanced.items() if key in STRICT_FIELDS}
            for key, value in self._advanced.items():
                if key in STRICT_FIELDS:
                    continue
                if value is None:
                    enrich.pop(key, None)
                else:
                    enrich[key] = value
            _set_strict(enrich, strict)
        name_secret(enrich, "api_key", ENRICH_KEY_NAME, bool(self._typed), self._instance)


def _set_strict(enrich, strict: dict) -> None:
    """The row "Strict" into [enrich.strict] of `enrich`: each field the form sent (a key of
    `strict`) set, or taken out when None; the table goes once nothing is left in it (the
    core's STRICT_SAMPLING holds then), and comes when a field is set. Keys by hand stay."""
    table = enrich.get("strict")
    if not isinstance(table, dict):
        if not any(value is not None for value in strict.values()):
            return
        enrich["strict"] = {}
        table = enrich["strict"]
    for key, value in strict.items():
        if value is None:
            table.pop(key, None)
        else:
            table[key] = value
    if not table:
        enrich.pop("strict", None)


def _tags_missing(config_dir: Path) -> str | None:
    """Why the language model cannot be saved yet, or None: the core refuses [enrich] without a
    valid tag file TAGS_FILE (NO_TAGS, with the reason of one it refuses)."""
    try:
        load_tags(config_dir / TAGS_FILE)
    except FileNotFoundError:
        return t(NO_TAGS, file=TAGS_FILE)
    except (OSError, UnicodeDecodeError, TagListError) as exc:
        return f"{t(NO_TAGS, file=TAGS_FILE)} ({exc})"
    return None


def set_up_home_wiki(config_path: Path) -> str:
    """Set up the home wiki, as at the start: with [enrich] there are summaries, and that is
    their home. "" once done (or nothing to do), else an ERRORS code: "homeauthor" while
    spine.toml has no author (AUTHOR_MISSING), "home" when it cannot be set up, its message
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
    if home is AUTHOR_MISSING:
        return "homeauthor"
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
    except ValueError as exc:     # a coded reason (thinking_ways) stays held: the form says it
        raise ConfigRejected(coded(f"[enrich] thinking_off: {exc}", exc.args[0])) from None
    written = extra_body.unwrap()
    kept = strip_ways(written, ways)
    if written and not kept:
        del enrich["extra_body"]
    else:
        keep_only(extra_body, kept)


def _tag_problem(folder: Path, text: str) -> str | None:
    """What the core's load_tags finds wrong with `text` as a tag file, or None: checked on a
    temporary file in `folder` (the instance's), removed again. The message names the line, not
    the temporary file. OSError (writing it) goes to the caller."""
    fd, name = tempfile.mkstemp(dir=folder, prefix=f".{TAGS_FILE}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        load_tags(name)
    except TagListError as exc:
        detail = str(exc).removeprefix(f"{name}:")
        return (t("settings.processing.errors.line", detail=detail) if detail[:1].isdigit()
                else detail.strip())
    finally:
        Path(name).unlink(missing_ok=True)
    return None


# "Redo every summary": the choices of its basis (the form's `basis`), whether each is --fresh.
REDO_BASES = {"previous": False, "fresh": True}


@bp.get("/settings/redo")
def redo():
    return _redo_page(read_redo(app_state().config_path))


@bp.post("/settings/redo")
def start_redo():
    """Start "Redo every summary": one job (redo_plan) of the basis the form chose, titled
    settings.redo.title in the language of the request, its `wiki rewrite --since` the time of
    this click (UTC, ISO with its zone); then the run panel. Refused (422, the page with why):
    a basis the page does not offer, a page that shows no button (no [enrich], no chat, a
    spine.toml or SSOT that cannot be read), a job that cannot start (job_error)."""
    fresh = REDO_BASES.get(flask.request.form.get("basis", ""))
    view = read_redo(app_state().config_path)
    if fresh is None:
        return _redo_page(view, t("settings.redo.bad_basis"), 422)
    if not _redo_offered(view):
        return _redo_page(view, status=422)
    since = datetime.now(UTC).isoformat()
    try:
        plan = redo_plan(app_state().config_path, since=since, fresh=fresh)
    except ActionError:     # spine.toml changed since it was read
        return _redo_page(view, job_error("config"), 422)
    code = start_job(t("settings.redo.title"), plan)
    if code is not None:
        return _redo_page(view, job_error(code), 422)
    return flask.redirect(flask.url_for("processing.page", _anchor="run"), code=303)


def _redo_offered(view: RedoView) -> bool:
    """Whether the page shows the button: spine.toml and the SSOT read, [enrich], a chat."""
    return view.error is None and view.enrich and view.chats > 0


def _redo_page(view: RedoView, refusal: str | None = None, status: int = 200):
    """redo.html of `view`, with `refusal` (why the start was refused) above it. Its button is
    locked while a job runs."""
    return flask.render_template("redo.html", view=view, offered=_redo_offered(view),
                                 refusal=refusal, running=page_run()["running"]), status
