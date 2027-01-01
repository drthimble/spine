"""The settings (spec §5.7, §5.8): the sections of spine.toml with a form each, and "Check" per
section, on four pages (PARTS), each a module with its blueprint of the same name, its page
(GET /settings/<part>) and its forms' routes: `sources` (the sources and the raw-file archive),
`processing` (the tags, and the language model with [app]'s batch size), `sinks` (the author,
the wikis, the Hindsight banks and their tags) and `data` (backup and restore, the switches
that start the companion apps with Spine, new versions, and where the instance keeps its files). A secondary
tab bar links the four; a page whose cards need something carries a red chip there that names
what (attention: its reasons, _attention_parts: their text). This module has GET /settings, which goes to the page
that needs something (needs_attention) or the first one, the checks ("Check", which go back to the
page of their section) and what the forms share.

A form changes its section through config_edit.edit_config (_edit), so whatever the core's
load_config accepts is saved and anything else is refused with its message; a refusal renders the
page of the section with 422, the message at the form and the inputs kept (never a secret: the
message says a secret typed in is not saved, _secret_not_kept); a save goes back to that page with
`?saved=<section>` (`uploaded=`, `removed=`), which says so at the section (saved). A secret goes
into a file of its own under secrets/ once spine.toml took the change that names it (Ruling
B3-R3); its value is never shown, logged or put back into a form.
"Check" runs `spine check` as a job of the runner, shown in the run panel of the page.

Each section is a card that folds (<details>, no JavaScript): closed it shows its title and one line
of state. A card is open where the setup still needs something (needs_attention), where a form was
refused or just saved (`?saved=` and the like), and where the address names it as `?open=<card>`:
a link to a card's #anchor names it so as well, since the browser never sends the anchor
(settings_url: the address of a card on its page). Within the Wiki and Hindsight cards each sink's
form folds under its "change" label, the form that adds one as well; it is open once refused,
and after a save of the sink the address names (`&item=<name>`).
An upload above MAX_CONTENT_LENGTH says so at the card it was for (too_large, which create_app
registers for the whole app).

The page's texts are keys of the catalogs (spine_app.i18n), their text made in the request's
language where they are shown: a module table names its keys with text_key."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from types import SimpleNamespace

import flask

from spine.errtext import os_reason
from spine_app.actions import Plan, one_step
from spine_app.companions import COMPANIONS
from spine_app.config_edit import ConfigRejected, edit_config
from spine_app.i18n import text_key
from spine_app.instance import Instance
from spine_app.queries.settings import (SettingsView, named_file_is_set, non_empty_file,
                                        read_settings)
from spine_app.thinking import check_enrich_plan
from spine_app.web.language import core_text, t
from spine_app.web.release import release_card
from spine_app.web.run_panel import job_error, page_run, run_context, start_job
from spine_app.web.state import app_state

bp = flask.Blueprint("settings", __name__)

# The pages of the settings, in the order of their tab bar: (the key of the title, cards in their
# order). Each is the blueprint of the module of its name.
PARTS = {"sources": (text_key("settings.parts.sources"), ("sources", "archive")),
         "processing": (text_key("settings.parts.processing"), ("tags", "enrich")),
         "sinks": (text_key("settings.parts.sinks"), ("author", "wiki", "hindsight")),
         "data": (text_key("settings.parts.data"), ("backup", "thalamus", "colliculus",
                                                     "versions"))}
# The page of each card.
PART_OF = {card: part for part, (_, cards) in PARTS.items() for card in cards}

# "Check" of a section that is no sink: the key of its card's title (the job's title is
# settings.check_title with it, in the language of the request that starts it) and the argv of
# `spine`. That of the language model is a job of its own (check_enrich_plan), titled
# ENRICH_CHECK_TITLE, which writes what its check found into spine.toml; saving a new [enrich],
# base_url or model starts it as well (processing).
CHECKS = {"sources": (text_key("settings.sources.sources"), ("check", "--sources"))}
ENRICH_CHECK_TITLE = text_key("settings.check_enrich")

# The confirmation of a saved form (the key of its text): the redirect names the message by its
# parameter and the section by its value; the page shows it for a known section only (no text of
# the address goes into the page). [app]'s batch size is a field of the language model's form.
SECTIONS = ("sources", "archive", "tags", "enrich", "author", "wiki", "hindsight", "thalamus",
            "colliculus", "versions")
DONE = {"saved": text_key("settings.done.saved"), "uploaded": text_key("settings.done.uploaded"),
        "removed": text_key("settings.done.removed"),
        # at a sink's card: its tags, not the sink
        "tags_removed": text_key("settings.done.tags_removed"),
        "checking": text_key("settings.done.checking"),
        "unchecked": text_key("settings.done.unchecked"),
        # a wiki saved without its working copy: its clone started, or left for later
        # (sinks._clone_if_missing)
        "cloning": text_key("settings.done.cloning"),
        "not_cloned": text_key("settings.done.not_cloned"),
        # a new source took the key file already there (sources.kept_key_file), with `?item=`
        "key_kept": text_key("settings.done.key_kept"),
        # a companion app's switch saved, and the app started or stopped with it, or switched off
        # with none running or answering (data.save_companion)
        "started": text_key("settings.done.started"),
        "stopped": text_key("settings.done.stopped"),
        "not_running": text_key("settings.done.not_running"),
        # GitHub answered (data.check_versions)
        "checked": text_key("settings.done.checked")}
_COMPANION_TITLES = {app.key: app.title for app in COMPANIONS}
_COMPANION_DONE = {DONE[done] for done in ("started", "stopped", "not_running")}
# The messages of `?error=<code>`: those of a job a save would have started, and that the home
# wiki cannot be set up (processing.set_up_home_wiki; why stands in the log), not without an
# author, or not now, as the runner is taken (those of the job: run_panel.job_error, every code of
# its JOB_ERRORS; the others the keys of ERRORS). A saved card shows it, else the top.
ERRORS = {"home": text_key("settings.errors.home"),
          "homeauthor": text_key("settings.errors.homeauthor"),
          "homelater": text_key("settings.errors.homelater")}
# The cards of the settings, in the order of their pages; `?open=<card>` opens one of these.
CARDS = tuple(PART_OF)

# What a card misses (attention): the key of each reason, the short text of the tab bar's chip.
# Those of the sources name the sources they hold; the order is that of the chip.
ATTENTION = {"no_source": text_key("settings.attention.no_source"),
             "folder_missing": text_key("settings.attention.folder_missing"),
             "no_file": text_key("settings.attention.no_file"),
             "tags_invalid": text_key("settings.attention.tags_invalid"),
             "tags_missing": text_key("settings.attention.tags_missing"),
             "app_invalid": text_key("settings.attention.app_invalid"),
             "no_model": text_key("settings.attention.no_model"),
             "no_working_copy": text_key("settings.attention.no_working_copy")}

# Keys of the messages the pages share (the text: t(…) where the message is made).
NO_FILE = text_key("settings.no_file")
STALE_SINKS = text_key("settings.stale_sinks")
# A refused form never fills a secret in again: the key of what its message adds when one was
# typed in, by the kind of secret, "token" or "key" (_secret_not_kept).
_NOT_KEPT = {"token": text_key("settings.not_kept.token"),
             "key": text_key("settings.not_kept.key")}


class _Stale(Exception):
    """The [[sources]] entry or the [sinks.<name>] a form names is no longer as the page showed it."""


@dataclass(frozen=True)
class Refusal:
    """A refused form: its section, the message, and `at`, the anchor of the place it stands:
    the form's own (its action names it, so the browser opens the page of the refusal there), or
    the card's when the page has no such place (the sink is gone). `field` names the field the
    message is about ("" for none: the page marks it), `inputs` are what the form sent, filled in
    again (never a secret)."""
    section: str
    message: str
    at: str
    field: str = ""
    inputs: dict = dataclasses.field(default_factory=dict)

    def inputs_at(self, section: str, at: str) -> dict | None:
        """The inputs, when this refused the form of `section` at `at` with any; else None."""
        return self.inputs if (self.section, self.at) == (section, at) and self.inputs else None


def form_values(refusal: Refusal | None, section: str, at: str, values: dict) -> SimpleNamespace:
    """What the form of `section` at `at` shows: `values` (the entry as it is, or a new one's
    defaults), with the inputs of a refusal of that form in their place; `at`, and the refusal
    itself while it is that form's (`refusal`: the page marks its field)."""
    inputs = refusal.inputs_at(section, at) if refusal is not None else None
    return SimpleNamespace(**{**values, **(inputs or {})}, at=at,
                           refusal=refusal if inputs is not None else None)


def language_choices(languages, current: str) -> list[tuple[str, str]]:
    """The choices of a form's language: `languages`, the packs that can be chosen (id, name:
    SettingsView.languages), and last `current`, the form's value, when it is none of them (a
    language written by hand, a pack gone or broken: the core refuses it), as unknown. An empty
    `current` adds nothing."""
    choices = list(languages)
    if current and current not in dict(languages):
        choices.append((current, t("settings.languages.unknown", id=current)))
    return choices


def render(status: int = 200, section: str | None = None, message: str | None = None, *,
           part: str | None = None, at: str | None = None, field: str = "",
           view: SettingsView | None = None, export=None, **inputs) -> tuple[str, int]:
    """The page `part` of PARTS (by default that of the card of `section`); with `section`,
    `message` stands at the form at `at` (by default the card of `section`), marks its `field`,
    and `inputs` fill that form again (Refusal); else the confirmation of a saved form, if the
    address has one. `view` is the page's read of the instance when the route has made it
    already and changed nothing since (read_settings otherwise). `export` (sources.ExportLinks)
    is what a manifest gave: its links stand at their source, in the Sources card, shown
    open."""
    part = part or PART_OF[section]
    if view is None:
        view = read_settings(app_state().instance)
    args = flask.request.args
    refusal = None
    if section:
        card = section
        place = at if at in anchors(view) else card
        # A field is marked at the form's own place, or at the card of a form of its own.
        marked = field if at is None or place == at else ""
        refusal = Refusal(section, message or "", place, marked, inputs)
    errors = {section: message} if section else {}
    done = {} if section else {card: _done_text(card, key, args, view)
                               for card, key in _confirmations(args).items()}
    error = None if section else _error_text(args.get("error", ""))
    # The message of the save stands at its card (the first one confirmed), else at the top.
    saved_card = next(iter(done), None)
    notes = {saved_card: error} if error and saved_card else {}
    asked = [*args.getlist("open"), *(["sources"] if export else [])]
    # The sink whose form was just saved (`?item=`): its form stays open.
    item = args.get("item", "")
    saved_sinks = {section: item for section in ("wiki", "hindsight") if section in done and item}
    running = page_run()["running"]
    if part == "sources":
        context = sources.page_context(view, refusal, export)
    elif part == "processing":
        context = processing.page_context(view, refusal)
    elif part == "sinks":
        context = sinks.page_context(view, refusal, saved_sinks)
    else:
        context = data.page_context()
    return flask.render_template(
        "settings.html", view=view, config_path=app_state().config_path, part=part,
        parts=PARTS, attention=_attention_parts(view), **context,
        # As the overview decides whether it sends the browser here.
        release_card=(release_card(result_only=True)
                      if view.config_error is not None or not view.sources else None),
        refusal=refusal, done=done, opened=open_cards(view, errors, done, asked),
        running=running, checks_locked=view.config_error is not None or running,
        error=None if notes else error, notes=notes), status


def anchors(view: SettingsView) -> frozenset[str]:
    """The places of the pages a refusal can stand at (Refusal.at): the cards, each source's row
    and each sink's (with its form), the forms that add one, and that of the summaries' language
    in the home wiki's row (sinks.SUMMARY_LANGUAGE_AT) while it is there: with [enrich] and a
    home wiki."""
    return frozenset((*CARDS, "source-new", "wiki-new", "hindsight-new",
                      *([sinks.SUMMARY_LANGUAGE_AT] if view.enrich and view.wiki else ()),
                      *(f"source-{source.index}" for source in view.sources),
                      *(f"sink-{name}" for name in _sink_names(view))))


def settings_url(card: str, **args) -> str:
    """The address of the card `card` on its page (PART_OF), with `args`."""
    return flask.url_for(f"{PART_OF[card]}.page", **args, _anchor=card)


def saved(section: str, done: str = "saved", item: str = "", error: str = "") -> flask.Response:
    """Back to the page of `section` at its card, which says DONE[done] there; `item` names the
    sink whose form was saved (its form stays open), `error` an ERRORS code: a job the
    save would have started, or the home wiki it could not set up."""
    args = {done: section}
    if item:
        args["item"] = item
    if error:
        args["error"] = error
    return flask.redirect(settings_url(section, **args), code=303)


def _edit(section: str, change, kept: dict, *, typed: str = "", what: str = "",
          stale: str = STALE_SINKS, at: str | None = None, field: str = ""):
    """edit_config(change): None once saved, else the page with the reason at the form `at` of
    `section` (render): the text of the key `stale` when `change` finds the entry the form names
    changed (_Stale), the core's refusal, or that spine.toml cannot be written. `kept` are the
    inputs filled in again, `field` the field a refusal is about (a form of one field); `typed`
    is a secret typed into the form, `what` its kind (_secret_not_kept)."""
    try:
        edit_config(app_state().config_path, change)
    except _Stale:
        message = t(stale)
    except ConfigRejected as exc:
        message = core_text(exc.text)
    except OSError as exc:
        message = _not_saved(exc)
    else:
        return None
    return render(422, section, _secret_not_kept(message, typed, what), at=at, field=field,
                  **kept)


@bp.get("/settings")
def page():
    """The page that needs something first (needs_attention, in the order of PARTS), else the
    first one; the address's parameters go along (the overview's ?error=, a link's ?open=)."""
    part = next(iter(_attention_parts(read_settings(app_state().instance))), next(iter(PARTS)))
    return flask.redirect(flask.url_for(f"{part}.page", **flask.request.args.to_dict(flat=False)),
                          code=303)


@bp.post("/settings/check/<part>")
def check(part: str):
    name = part.removeprefix("sink-")
    # The job's title is in the language of the request that starts it.
    if part == "enrich":
        return _start(t(ENRICH_CHECK_TITLE), check_enrich_plan(app_state().config_path),
                      "processing")
    if part in CHECKS:
        card, argv = CHECKS[part]
        title = t("settings.check_title", what=t(card))
        page_part = "sources"
    elif name != part and name and name in _sink_names(read_settings(app_state().instance)):
        title, argv = t("settings.check_title", what=name), ("check", "--sink", name)
        page_part = "sinks"
    else:
        flask.abort(404)
    return _start(title, one_step(argv), page_part)


def _start(title: str, plan: Plan, part: str) -> flask.Response:
    """Start the job of `plan` titled `title`; back to the page `part` of PARTS, which shows it
    (or why it did not start)."""
    code = start_job(title, plan)
    args = {"error": code} if code else {}
    return flask.redirect(flask.url_for(f"{part}.page", **args), code=303)


def too_large(error):
    """The app's answer to an upload above MAX_CONTENT_LENGTH (413): the page with the message at
    the card of the upload. A backup to restore is the backup card's upload; every other is a
    source's, at its row when the address names it."""
    message = t("settings.too_large", limit=upload_limit())
    # The page is that of the upload's card, whatever the upload was for; its run panel returns
    # there. Set before anything reads the request's values: they would parse the body again.
    backup = flask.request.endpoint == "data.restore"
    flask.g.page_run = run_context(app_state().runner.current(),
                                   "data" if backup else "sources")
    if backup:
        return render(413, "backup", message)
    index = (flask.request.view_args or {}).get("index")
    return render(413, "sources", message, at=None if index is None else f"source-{index}")


def upload_limit() -> str:
    """The app's MAX_CONTENT_LENGTH for the page: "512 MB", or in bytes below one MB."""
    limit = flask.current_app.config["MAX_CONTENT_LENGTH"]
    return f"{limit // 2**20} MB" if limit >= 2**20 else t("settings.bytes", n=limit)


def _error_text(code: str) -> str | None:
    """The text of the ?error= code `code`: a job's (every code of run_panel.JOB_ERRORS: the
    overview and the approvals send theirs here too) or one of ERRORS; None for any other code."""
    return job_error(code) or (t(ERRORS[code]) if code in ERRORS else None)


def _done_text(card: str, key: str, args, view: SettingsView) -> str:
    """The confirmation of the key `key` (of DONE) at `card`: that of a companion app's card names
    the app; that of a new source which took the key file already there names that file
    (sources.kept_key_file of `?item=`), or is a plain "saved" when the address names no such
    source."""
    if card in _COMPANION_TITLES:
        return t(key, name=_COMPANION_TITLES[card])
    if key in _COMPANION_DONE:              # of no other card: an address typed by hand
        return t(DONE["saved"])
    if key != DONE["key_kept"]:
        return t(key)
    file = sources.kept_key_file(view, args.get("item", ""))
    return t(key, file=file) if file else t(DONE["saved"])


def _confirmations(args) -> dict[str, str]:
    """{section: key of the message} of the confirmation in the query `args`: for known sections
    only."""
    return {args[key]: text for key, text in DONE.items() if args.get(key) in SECTIONS}


def needs_attention(view: SettingsView) -> frozenset[str]:
    """The cards where the setup still needs something: the pages show them open, and the tab
    bar marks their pages. All of them while the core rejects spine.toml (its message may be
    about any section), else those of attention."""
    if view.config_error is not None:
        return frozenset(CARDS)
    return frozenset(attention(view))


def attention(view: SettingsView) -> dict[str, tuple[tuple[str, tuple[str, ...]], ...]]:
    """{card: its reasons} of the cards where the setup still needs something, each reason
    (its key of ATTENTION, the names of the sources it holds: () for a reason of no source).
    Nothing while the core rejects spine.toml (needs_attention opens every card then). The
    reasons:
    - sources: no source yet (no_source), one whose path is missing (folder_missing), or one of
      a format that reads its files in place (consumes false: claude-code) whose folder holds no
      file of its pattern (no_file), likely the wrong folder. A format that consumes its files
      has every run remove those it read (a source that fetches, `url`, as one the user uploads
      to), so its empty folder is how a run leaves it, no gap. A reason names every source it
      holds, in the order of spine.toml;
    - tags: no valid tag file while [enrich] reads it (tags_missing), or one the core's
      load_tags refuses (tags_invalid: a list of its own written);
    - enrich: [app] unusable (app_invalid: the form's "Chats per update" repairs that), or valid
      tags but no [enrich] yet (no_model: the tags are for the language model);
    - wiki: a wiki without its working copy (no_working_copy).
    A key or token "not set" alone opens no card: the core takes each as optional (an
    endpoint without a key, Hindsight without auth, pushes with your own git credentials); the
    card's state line says it instead."""
    if view.config_error is not None:
        return {}
    reasons: dict[str, list[tuple[str, tuple[str, ...]]]] = {}

    def add(card: str, reason: str, names: tuple[str, ...] = ()) -> None:
        reasons.setdefault(card, []).append((ATTENTION[reason], names))

    if not view.sources:
        add("sources", "no_source")
    for reason, misses in (("folder_missing", lambda s: not s.exists),
                           ("no_file", lambda s: s.exists and s.files == 0 and not s.consumes)):
        if names := tuple(s.name for s in view.sources if misses(s)):
            add("sources", reason, names)
    if view.tag_count is None and ((view.enrich and not view.tags_elsewhere)
                                   or view.tags_text.strip()):
        add("tags", "tags_invalid" if view.tags_text.strip() else "tags_missing")
    if view.app_error:
        add("enrich", "app_invalid")
    if view.enrich is None and view.tag_count:
        add("enrich", "no_model")
    if any(not w.repo_exists for w in _wikis(view)):
        add("wiki", "no_working_copy")
    return {card: tuple(reasons[card]) for card in CARDS if card in reasons}


def open_cards(view: SettingsView, errors: dict, done: dict, asked: list[str]) -> frozenset[str]:
    """The cards the page shows open: those of needs_attention, the one whose form was refused or
    just saved (`errors`, `done`: {section: message}), and the cards of CARDS among `asked` (the
    address's `?open=`; anything else opens nothing)."""
    return needs_attention(view) | set(errors) | set(done) | (set(asked) & set(CARDS))


def _attention_parts(view: SettingsView) -> dict[str, str]:
    """{page: the text of its chip in the tab bar} of the pages of PARTS with a card of
    attention, in their order: its cards' reasons in the order of its cards, each with the
    names of its sources in brackets, joined by " · ". The core rejecting spine.toml marks
    none: every page shows its message."""
    cards = attention(view)
    parts = {}
    for part, (_, part_cards) in PARTS.items():
        texts = [t(key) + (f" ({', '.join(names)})" if names else "")
                 for card in part_cards for key, names in cards.get(card, ())]
        if texts:
            parts[part] = " · ".join(texts)
    return parts


def _not_saved(exc: OSError) -> str:
    return t("settings.not_saved", reason=os_reason(exc))


def _secret_not_kept(message: str, given: str, what: str) -> str:
    """`message` of a refused form, and when a secret was typed in (`given`, never shown) the
    sentence that it is not saved: the form does not fill it in again, and a save with the field
    left empty keeps the secret as it was (none, on a new sink). `what` is the kind of secret,
    "token" or "key" (_NOT_KEPT). A `message` without a final period (the core's, an OSError's)
    gets one first."""
    if not given:
        return message
    end = "" if message.endswith((".", "!", "?")) else "."
    return f"{message}{end} {t(_NOT_KEPT[what])}"


def name_secret(table, key: str, form_file: str, typed: bool, instance: Instance) -> None:
    """Point the secret `key` (api_key, token) of `table` (a source's, the language model's, a
    wiki's or Hindsight server's connection) at secrets/`form_file`: when one was typed in (it
    replaces a `<key>_env`), or when none is set and that file was placed there by hand. Else
    the secret stays as it is."""
    path = f"secrets/{form_file}"
    if typed:
        table.pop(f"{key}_env", None)
        table[f"{key}_file"] = path
    elif (f"{key}_env" not in table
          and not named_file_is_set(table.get(f"{key}_file"), instance.config_path.parent)
          and non_empty_file(instance.secrets_dir / form_file)):
        table[f"{key}_file"] = path


def _wikis(view: SettingsView) -> tuple:
    """The wikis of `view`: the home wiki first, then the others in the order of spine.toml."""
    return (*([view.wiki] if view.wiki else ()), *view.other_wikis)


def _sink_names(view: SettingsView) -> set[str]:
    """The sinks the page offers "Check" for: the wikis and the Hindsight banks."""
    return {sink.name for sink in (*view.hindsight, *_wikis(view))}


# The pages; they use the names above. create_app registers BLUEPRINTS.
from spine_app.web.settings import data, processing, sinks, sources  # noqa: E402

BLUEPRINTS = (bp, sources.bp, processing.bp, sinks.bp, data.bp)
