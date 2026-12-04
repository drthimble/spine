"""The settings' page Sinks: the top-level author (the card Author), the wikis and the
Hindsight banks (the tables [sinks.<name>]), and their tags.

A wiki or a bank is a sink, [sinks.<name>], and the connection it names: a wiki's remote in
[wikis.<name>] (its `wiki`), a bank's server in [hindsight.<name>] (its `hindsight`); the token
and the key are the connection's. A new sink's connection gets the sink's name, which no
connection may have yet (written by hand, for another program: the form would overwrite it). One
written by hand under another name, or shared by several sinks, is shown and saved where the
sink's reference points. Removing a sink takes its connection along unless another sink names it.
A sink keeps its name, whatever its provider or approval (the forms refuse another, NAME_KEPT):
the name is its identity, as a bank's is in Hindsight, and its approvals are kept under it
(spine.approvals); for another name, remove it and add a new one.

The home wiki (`home = true`) is local, without a connection and without pages: the app sets it up
itself (spine_app.home_wiki), and "Remove" takes it out only while there is no [enrich] (with one,
the app would set it up again). The form Wiki writes a further wiki, always with a connection and
its forge (the one chosen, Forgejo or GitLab: a form without the field keeps the wiki's, a new wiki
gets NEW_FORGE), never `home`, and its working copy below wikis/; `spine wiki init --sink <name>
--pages yes|no` makes that, as a job: a clone, or for a wiki without a connection a git
repository, with a _meta/wiki.toml unless the repository has one (whose values win): the
author of the card Author its maintainer, and topic pages as the box "Build topic pages" of the
form or the button says (init_pages; the home wiki never: `--pages no`). A save of a wiki whose
working copy is missing starts that job itself (_clone_if_missing), so a clone that fails shows
at once in the run panel; its row's button "Create working copy" stays as the retry while the
working copy is missing. A working copy that is there without a _meta/wiki.toml (a wiki removed
and added again, which keeps it; one from before the settings) has the button "Set up settings"
instead, the same `spine wiki init` with the same box, which finds the repository present and
writes the settings into it. A wiki without a connection is shown, checked and given its working
copy, but has no form. A form names the sink it edits by `original_name` and changes only the
keys it has fields for. A secret typed in goes into the file of the connection's name (the
sink's, unless written by hand otherwise). Both forms set the approval and the tag filter
(`tags`, `include_untagged`: _set_filter checks the tags against the tag list, which the core
does only when it runs); a bank's also "with author", the top-level `author` of the card Author
(plan E4, R6): a wiki's chat files and commits always carry it. A wiki needs that author (its
form is refused without one: NEEDS_AUTHOR; the card points at the card Author), as does the home
wiki, which the app sets up once the author is saved (save_author).

A wiki's row shows its settings, its working copy's _meta/wiki.toml (WikiForm.settings), read
only: topic pages, maintainer, what it accepts, agents. Where the author is its maintainer
(WikiForm.maintains), a form in its fold "Edit" changes them by a job, `spine wiki settings
--sink <name> --maintainer=… --accepts … --pages … --agents …` (save_wiki_settings), which
commits and publishes the file; for everyone else they are shown only.

The tags the wikis bring along (their _meta/tags.txt) have two buttons at the sinks' rows, each
sending the tags the page showed: "Add" adds those of a wiki's own list that its filter
lacks (WikiForm.missing_tags) to the end of its `tags`, "Remove" takes from a sink's `tags` the
tags in no list (stale_tags), and the filter with include_untagged when none is left. Both
compute the tags anew first: other ones than shown (another tab, a changed file) are STALE_SINKS.
The home wiki has neither: its filter exists only by hand, the app never edits it.

The language of the summaries ([enrich] language) is chosen at the home wiki's row, as long as there
is an [enrich] (save_summary_language), in its fold "Edit" as every wiki's form (with the home
wiki's own form, when it has a forge): the home wiki follows it, and its own form (with a
connection, by hand) then has no language. A `language` of its own, by hand, counts only for its
pages (where this instance builds them): the row says so then, and no form changes it. The form
of the language model has no language.

A wiki whose pages this instance builds (WikiForm.pages: its _meta/wiki.toml) has the thresholds
of its topic pages (PAGE_RULE_KEYS: split_tokens, ...) in its form's fold "Advanced", each a
whole number: an empty field takes the key out (the core's default, PAGE_DEFAULTS, holds), a
field the request lacks leaves its key as written, the core checks the range.

The refusals are keys of the catalogs, their text made where they are raised (t)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import SimpleNamespace

import flask

from spine.config import CONNECTIONS, EVENT_SOURCES, NAME, PAGE_RULE_KEYS
from spine.errtext import os_reason
from spine.wiki.forge import DEFAULT_BRANCH
from spine.wiki.forges import FORGES
from spine.wiki.language import DEFAULT_LANGUAGE
from spine.wiki.authors import name_problem
from spine.wiki.plan import PageRules
from spine.wiki.settings import ACCEPTS
from spine_app.actions import one_step
from spine_app.config_edit import (ConfigRejected, drop_named, named_tables, set_named,
                                   write_secret)
from spine_app.i18n import text_key
from spine_app.queries.settings import (TOKEN_DEFAULTS, hindsight_key_name, masked_url,
                                        read_settings, tag_names, wiki_token_name)
from spine_app.web.filters import forge_name
from spine_app.web.language import t
from spine_app.web.run_panel import start_job
from spine_app.web.settings import (STALE_SINKS, Refusal, _edit, _secret_not_kept, _Stale, _start,
                                    _wikis, form_values, language_choices, name_secret, render,
                                    saved)
from spine_app.web.settings.processing import set_up_home_wiki
from spine_app.web.state import app_state

bp = flask.Blueprint("sinks", __name__)


@bp.get("/settings/sinks")
def page():
    return render(part="sinks")

# The forge of a NEW wiki: its form starts on it, and a new wiki sent without the field gets
# it. An existing wiki keeps its own forge (also when sent without the field).
NEW_FORGE = "forgejo"
# A sink's name in the forms is the core's rule (spine.config.NAME), the one Thalamus
# shares; a refusal says the rule and proposes a name that keeps it (bad_name).
NAME_RULE = text_key("settings.sinks.errors.name_rule")
# The German letters ä, ö, ü, ß of a refused name, spelled out in the name proposed instead:
# data, keyed by their code points, as no string of the app's code holds German.
_UMLAUTS = str.maketrans({0xE4: "ae", 0xF6: "oe", 0xFC: "ue", 0xDF: "ss"})
_NOT_IN_NAME = re.compile(r"[^a-z0-9_]+")
# The name filled in the form that adds the very first wiki; only there: sent blank, a name is
# refused (NAME), never filled in.
DEFAULT_WIKI = "wiki"
# The key of the title of the job that makes a wiki's working copy: the name of its button; and
# of the one that writes the settings into a working copy that is there without them.
WIKI_INIT_TITLE = text_key("forms.init_wiki")
SETTINGS_INIT_TITLE = text_key("forms.init_settings")
# The key of the title of the job that changes a wiki's settings (save_wiki_settings).
WIKI_SETTINGS_TITLE = text_key("settings.sinks.wiki.settings_title")
# The key of the title of the job that rebuilds all topic pages (regen_wiki).
WIKI_REGEN_TITLE = text_key("settings.sinks.wiki.regen")
NO_PAGES_BUILT = text_key("settings.sinks.errors.no_pages_built")
# What a wiki may accept (its _meta/wiki.toml `accepts`): (value, the key of its name).
ACCEPT_NAMES = {"chats": text_key("settings.sinks.wiki.accepts_chats"),
                "facts": text_key("settings.sinks.wiki.accepts_facts")}
# What a new _meta/wiki.toml accepts unless its boxes say otherwise (`spine wiki init`'s
# default).
INIT_ACCEPTS = ("chats",)
# The keys of the refusals (their text: t(…) where they are raised).
NO_HOME_REMOVAL = text_key("settings.sinks.errors.no_home_removal")
NO_LOCAL_EDIT = text_key("settings.sinks.errors.no_local_edit")
NO_AUTHOR = text_key("settings.sinks.errors.no_author")
NEEDS_AUTHOR = text_key("settings.sinks.errors.needs_author")
BAD_MAINTAINER = text_key("settings.sinks.errors.bad_maintainer")
NOT_MAINTAINER = text_key("core.wiki.not_maintainer")
# The card Author's keys, at the top of spine.toml: the name and the e-mail.
AUTHOR_KEYS = ("author", "author_email")
NO_TAG_LIST = text_key("settings.sinks.errors.no_tag_list")
NAME_KEPT = text_key("settings.sinks.name_kept")
NO_ENRICH = text_key("settings.sinks.errors.no_enrich")
# The place of the form of the summaries' language in the home wiki's row (its anchor).
SUMMARY_LANGUAGE_AT = "summary-language"
# The thresholds of the topic pages in a wiki form's "Advanced", each with the core's default.
PAGE_DEFAULTS = {key: getattr(PageRules, keyword) for key, keyword in PAGE_RULE_KEYS.items()}
_DIGITS = re.compile(r"[0-9]{1,9}")
# The forges of the wiki form, (key, name) in the order of the field: those the core knows.
FORGE_CHOICES = tuple((key, forge_name(key)) for key in sorted(FORGES))


def page_context(view, refusal: Refusal | None, saved_sinks: dict[str, str]) -> dict:
    """What settings.html needs of this part: the forges, and the values of its forms (the
    author, the summaries' language, each wiki's and bank's, the two that add one), a refused
    one's inputs in their place (form_values). `saved_sinks` names the sink of a card ("wiki",
    "hindsight") whose form was just saved: it stays open, as does a refused one and the form
    that adds a first one."""
    names = view.tag_names
    wikis = _wikis(view)
    languages = _wiki_languages(view)
    summary_form = form_values(refusal, "wiki", SUMMARY_LANGUAGE_AT, dict(
        language=view.enrich.language if view.enrich else DEFAULT_LANGUAGE))
    summary_form.languages = language_choices(view.languages, summary_form.language)
    # A home wiki's own `language` (by hand) counts only for its pages: where this instance
    # builds them.
    home = view.wiki
    home_pages = home is not None and home.pages
    home_language = home.language if home_pages else ""
    max_output = (view.enrich.tokens or {}).get("max_output_tokens") if view.enrich else None
    if type(max_output) is not int or max_output < 1:     # unset, or one the core refuses
        max_output = TOKEN_DEFAULTS["max_output_tokens"]
    return dict(
        page_defaults=PAGE_DEFAULTS, max_output=max_output, split_third=max_output // 3,
        summary_form=summary_form,
        home_language=dict(view.languages).get(home_language, home_language),
        home_pages_follow=home_pages and not home_language,
        forges=FORGE_CHOICES,
        default_branch=DEFAULT_BRANCH,
        author_form=form_values(refusal, "author", "author", dict(
            author=view.author, author_email=view.author_email)),
        # The home wiki's form has no language while its row chooses the summaries' language.
        wiki_forms={wiki.name: _wiki_form(refusal, wiki, names, saved_sinks.get("wiki"),
                                          languages,
                                          own_language=not (view.enrich and wiki is view.wiki))
                    for wiki in wikis},
        new_wiki=_wiki_form(refusal, None, names, None, languages, add_first=not wikis,
                            new_name="" if wikis else DEFAULT_WIKI),
        # Each wiki's settings, a line of its row; those the author maintains, a form each
        # (save_wiki_settings).
        settings_lines={wiki.name: _settings_line(wiki) for wiki in wikis},
        settings_forms={wiki.name: _settings_form(refusal, wiki) for wiki in wikis
                        if wiki.maintains},
        accept_choices=tuple((value, t(ACCEPT_NAMES[value])) for value in ACCEPTS),
        bank_forms={bank.name: _bank_form(refusal, bank, names, saved_sinks.get("hindsight"))
                    for bank in view.hindsight},
        new_bank=_bank_form(refusal, None, names, None, add_first=not view.hindsight))


def _wiki_languages(view) -> tuple[tuple[str, str], tuple[tuple[str, str], ...]]:
    """What the wiki forms' language offers: first "as the summaries" (""), named by the pack of
    [enrich] language (DEFAULT_LANGUAGE without [enrich]; its id when no pack has it), and the
    packs that can be chosen (SettingsView.languages)."""
    summaries = view.enrich.language if view.enrich else DEFAULT_LANGUAGE
    same = t("settings.sinks.wiki.language_same", name=dict(view.languages).get(summaries,
                                                                                 summaries))
    return ("", same), view.languages


def _wiki_form(refusal: Refusal | None, wiki, names, saved: str | None, languages, *,
               add_first: bool = False, new_name: str = "",
               own_language: bool = True) -> SimpleNamespace:
    """The values of the form of the wiki `wiki` (a WikiForm; None: the form that adds one, its
    name first `new_name`), and the choices of its language (`languages`: _wiki_languages, and
    the form's language when it is none of them, language_choices). The forge is the one sent,
    else the wiki's, else NEW_FORGE; the language the one sent, else the wiki's (a form without
    the field: a wiki without pages, or the home wiki, whose row chooses the language instead:
    not `own_language`). A form whose save makes the working copy (a new wiki, one without it but
    the home wiki) has the box init_pages, ticked unless a refused form sent it unticked, and
    the boxes init_accepts (INIT_ACCEPTS ticked, else as a refused form sent them)."""
    if wiki is None:
        values = dict(original_name="", name=new_name, forge=NEW_FORGE, web_url="",
                      branch=DEFAULT_BRANCH, language="", pages=True,
                      init_pages=True, init_accepts=INIT_ACCEPTS,
                      **dict.fromkeys(PAGE_RULE_KEYS, ""),
                      **_routing_values(None))
    else:
        values = dict(original_name=wiki.name, name=wiki.name, forge=wiki.forge,
                      web_url=wiki.web_url, branch=wiki.branch,
                      language=wiki.language,
                      pages=wiki.pages, init_pages=True, init_accepts=INIT_ACCEPTS,
                      **{key: "" if value is None else str(value)
                         for key in PAGE_RULE_KEYS
                         for value in ((wiki.page_rules or {}).get(key),)},
                      **_routing_values(wiki))
    form = form_values(refusal, "wiki", f"sink-{wiki.name}" if wiki else "wiki-new", values)
    if wiki is not None:
        form.name = wiki.name                      # read-only: a sink keeps its name
    form.forge = form.forge or values["forge"]     # a page without the field keeps the wiki's
    if form.language is None:                      # so does a page without the language
        form.language = values["language"]
    same, packs = languages
    form.languages = [same, *language_choices(packs, form.language)]
    form.own_language = own_language
    form.init_pages_box = wiki is None or not (wiki.repo_exists or wiki.home)
    # "Advanced" stands open while one of its fields is set or refused.
    form.pages_open = any(getattr(form, key, "") for key in PAGE_RULE_KEYS) or bool(
        form.refusal and form.refusal.field in PAGE_RULE_KEYS)
    return _with_boxes(form, wiki, names, add_first or (wiki is not None and saved == wiki.name))


def _bank_form(refusal: Refusal | None, bank, names, saved: str | None, *,
               add_first: bool = False) -> SimpleNamespace:
    """The values of the form of the Hindsight bank `bank` (a HindsightForm; None: the form that
    adds one)."""
    if bank is None:
        values = dict(original_name="", name="", url="", bank="", content="chat",
                      no_create_bank=False, async_sources=(), with_author=False,
                      **_routing_values(None))
    else:
        values = dict(original_name=bank.name, name=bank.name, url=bank.url,
                      bank=bank.bank, content=bank.content or "chat",
                      no_create_bank=not bank.create_bank, async_sources=bank.async_sources,
                      with_author=bank.with_author, **_routing_values(bank))
    form = form_values(refusal, "hindsight", f"sink-{bank.name}" if bank else "hindsight-new",
                       values)
    if bank is not None:
        form.name = bank.name                      # read-only: a sink keeps its name
    form.event_sources = EVENT_SOURCES             # a box each (async_sources)
    return _with_boxes(form, bank, names, add_first or (bank is not None and saved == bank.name))


def _routing_values(sink) -> dict:
    """The routing fields of the sink `sink` (None: a new one's defaults)."""
    if sink is None:
        return dict(approval="auto", tags=(), include_untagged=False)
    return dict(approval=sink.approval, tags=sink.tags, include_untagged=sink.include_untagged)


def _settings_line(wiki) -> str:
    """The line of the row of the wiki `wiki` (a WikiForm) that says its _meta/wiki.toml: its
    values, why it cannot be read, that its working copy is of the old format (to be deleted
    and set up anew), or that it is missing (once there is a working copy; "" before)."""
    settings = wiki.settings
    if settings is not None:
        yes_no = {True: t("settings.sinks.wiki.yes"), False: t("settings.sinks.wiki.no")}
        accepts = ", ".join(t(ACCEPT_NAMES[value]) for value in settings.accepts)
        return t("settings.sinks.wiki.settings_line", pages=yes_no[settings.pages],
                 maintainer=settings.maintainer,
                 accepts=accepts or t("settings.sinks.wiki.accepts_none"),
                 agents=yes_no[settings.agents])
    if wiki.settings_error:
        return t("settings.sinks.wiki.settings_error", error=wiki.settings_error)
    if wiki.old_format:                  # `spine wiki init` refuses it: say what to do instead
        return t("core.wiki.old_format", path=wiki.repo, file=wiki.old_format)
    if wiki.repo_exists:
        return t("settings.sinks.wiki.settings_missing")
    return ""


def _settings_form(refusal: Refusal | None, wiki) -> SimpleNamespace:
    """The values of the form of the settings of the wiki `wiki` (a WikiForm the author
    maintains): its _meta/wiki.toml as read, a refused form's inputs in their place. It shares
    the place of the wiki's row (sink-<name>), where its message stands."""
    settings = wiki.settings
    return form_values(refusal, "wiki", f"sink-{wiki.name}", dict(
        maintainer=settings.maintainer, accepts=settings.accepts, topic_pages=settings.pages,
        agents=settings.agents))


def _with_boxes(form: SimpleNamespace, sink, names, opened: bool) -> SimpleNamespace:
    """`form` with whether its fold is open (a refused form, a saved one, the first to add) and
    its tag boxes (R4): one per tag of the list `names`, ticked as the form has them. Without
    a valid list (`names` None) the boxes are locked and show the sink's filter as written,
    whatever a refused form sent: a locked box sends nothing, and the form leaves the filter as
    it is."""
    locked = names is None
    form.open = opened or form.refusal is not None
    form.tag_boxes = SimpleNamespace(
        listed=names or (), locked=locked,
        chosen=(sink.tags if sink else ()) if locked else form.tags,
        untagged=(sink.include_untagged if sink else False) if locked else form.include_untagged)
    return form


# --- the author ----------------------------------------------------------------------------------

@bp.post("/settings/author")
def save_author():
    # The form holds both: a field left empty removes its key (the e-mail alone is an author of
    # the commits too); neither is refused.
    given = {key: flask.request.form.get(key, "") for key in AUTHOR_KEYS}
    values = {key: value.strip() for key, value in given.items()}
    if not any(values.values()):
        return render(422, "author", t(NO_AUTHOR), field="author", **given)

    def change(doc) -> None:
        for key, value in values.items():   # the core checks them
            if value:
                doc[key] = value
            else:
                doc.pop(key, None)

    response = _edit("author", change, given)
    if response is not None:
        return response
    # The home wiki waited for an author (home_wiki.AUTHOR_MISSING): set up now, as the start
    # does.
    return saved("author", error=set_up_home_wiki(app_state().config_path))


@bp.post("/settings/author/remove")
def remove_author():
    # The core refuses while a sink has with_author = true; its message names the sink.
    def change(doc) -> None:
        for key in AUTHOR_KEYS:
            doc.pop(key, None)

    return _edit("author", change, {}) or saved("author", "removed")


# --- the language of the summaries, at the home wiki ----------------------------------------------

@bp.post("/settings/summary-language")
def save_summary_language():
    # [enrich] language, which the core checks (a language that is no pack is refused with its
    # text); without [enrich] (removed meanwhile) there is nothing to set it in: NO_ENRICH.
    sent = flask.request.form.get("language", "")
    language = sent.strip()

    def change(doc) -> None:
        enrich = doc.get("enrich")
        if enrich is None:
            raise _Stale
        if not isinstance(enrich, dict):
            raise ConfigRejected.coded("config.enrich_not_table")
        enrich["language"] = language

    response = _edit("wiki", change, {"language": sent}, stale=NO_ENRICH, at=SUMMARY_LANGUAGE_AT,
                     field="language")
    if response is not None:
        return response
    # The home wiki's fold "Edit", which holds the form, stays open (`item`).
    home = read_settings(app_state().instance).wiki
    return saved("wiki", item=home.name if home is not None else "")


# --- the wikis -----------------------------------------------------------------------------------

@bp.post("/settings/wiki")
def save_wiki():
    wiki = _WikiInput.of(flask.request.form)
    kept = wiki.kept()
    token = flask.request.form.get("token", "").strip()     # never logged, never shown again
    at = f"sink-{wiki.original}" if wiki.original else "wiki-new"

    def refused(message: str, field: str = "") -> tuple[str, int]:
        return render(422, "wiki", _secret_not_kept(message, token, "token"), at=at, field=field,
                      **kept)

    if wiki.original and wiki.name != wiki.original:
        return refused(t(NAME_KEPT), "name")
    if not NAME.fullmatch(wiki.name):
        return refused(bad_name(wiki.name), "name")
    if wiki.forge is not None and wiki.forge not in FORGES:
        return refused(_unknown_forge(), "forge")
    bad = wiki.bad_page_rule()
    if bad is not None:
        return refused(t("settings.sinks.errors.whole_number", key=bad), bad)
    instance = app_state().instance
    names = tag_names(instance.config_path)
    secret = {}                 # the secret file of the connection saved

    def change(doc) -> None:
        # Its chat files and commits carry the author, the maintainer of a new _meta/wiki.toml:
        # asked for here, before the core refuses the wiki (config.author_missing).
        if not doc.get("author"):
            raise ConfigRejected(t(NEEDS_AUTHOR))
        table = (_named_sink(_existing_tables(doc, "sinks"), wiki.original, "wiki")
                 if wiki.original else None)
        if table is not None and "wiki" not in table:
            raise ConfigRejected(t(NO_LOCAL_EDIT))
        new = table is None
        table, connection_name = _saved_sink(doc, "wiki", table, wiki.original, wiki.name,
                                             {"repo": f"wikis/{wiki.name}"})
        connection = named_tables(doc, "wikis")[connection_name]
        wiki.write(table, connection, new=new)
        wiki.routing.apply(table, names)
        secret["name"] = wiki_token_name(connection_name)
        name_secret(connection, "token", secret["name"], bool(token), instance)

    response = _edit("wiki", change, kept, typed=token, what="token", at=at)
    if response is not None:
        return response
    if token:
        try:
            write_secret(instance, secret["name"], token)
        except OSError as exc:
            return refused(t("settings.secret.token_not_saved", reason=os_reason(exc)))
    return _clone_if_missing(wiki.name, wiki.init_pages, wiki.init_accepts)


def _sent_accepts(form) -> tuple[str, ...] | None:
    """What the boxes init_accepts of a form say a new _meta/wiki.toml accepts, in the order of
    ACCEPTS (another value sent is no box of the page); None from a page without them (its
    marker init_accepts_box: an unticked box sends nothing, so none ticked is "nothing")."""
    if form.get("init_accepts_box") != "1":
        return None
    return tuple(value for value in ACCEPTS if value in form.getlist("init_accepts"))


def _init_argv(wiki, pages: bool, accepts: tuple[str, ...] | None) -> tuple[str, ...]:
    """`wiki init` of the wiki `wiki` (a WikiForm), with topic pages as `pages` says (the box
    init_pages), never for the home wiki, and what it accepts as `accepts` says (the boxes
    init_accepts; None: the CLI's default, chats)."""
    argv = ("wiki", "init", "--sink", wiki.name,
            "--pages", "yes" if pages and not wiki.home else "no")
    return argv if accepts is None else (*argv, "--accepts", ",".join(accepts))


def _clone_if_missing(name: str, pages: bool, accepts: tuple[str, ...] | None) -> flask.Response:
    """Back to the wiki `name` just saved; when it has a forge and no working copy yet, with its
    `spine wiki init` started (_init_argv, with `pages` and `accepts`; DONE "cloning", the run
    in the run panel), or said to be left for later while a job runs or a short action holds
    the runner (DONE "not_cloned"), or why the job did not start (`error`)."""
    view = read_settings(app_state().instance)
    wiki = next((w for w in _wikis(view) if w.name == name), None)
    if wiki is None or not wiki.forge or wiki.repo_exists:
        return saved("wiki", item=name)
    code = start_job(t(WIKI_INIT_TITLE), one_step(_init_argv(wiki, pages, accepts)))
    if code is None:
        return saved("wiki", "cloning", item=name)
    if code in ("busy", "held"):
        return saved("wiki", "not_cloned", item=name)
    return saved("wiki", item=name, error=code)


@bp.post("/settings/wiki/<name>/init")
def init_wiki(name: str):
    view = read_settings(app_state().instance)
    wiki = next((w for w in _wikis(view) if w.name == name), None)
    if wiki is None:
        return render(422, "wiki", t(STALE_SINKS), view=view)
    # The button of a working copy without settings writes them (the CLI finds it present).
    title = SETTINGS_INIT_TITLE if wiki.repo_exists else WIKI_INIT_TITLE
    form = flask.request.form
    return _start(t(title), one_step(_init_argv(wiki, "init_pages" in form,
                                                _sent_accepts(form))), "sinks")


@bp.post("/settings/wiki/<name>/settings")
def save_wiki_settings(name: str):
    # Only a wiki whose _meta/wiki.toml the page showed, and only its maintainer: the CLI checks
    # both again after pulling the forge's branch, and the values (WikiSettings). The boxes of
    # `accepts` are those of ACCEPTS; another value sent is no box of the page.
    form = flask.request.form
    maintainer = form.get("maintainer", "")
    accepts = tuple(value for value in ACCEPTS if value in form.getlist("accepts"))
    pages, agents = "topic_pages" in form, "agents" in form
    kept = dict(maintainer=maintainer, accepts=accepts, topic_pages=pages, agents=agents)
    view = read_settings(app_state().instance)
    wiki = next((w for w in _wikis(view) if w.name == name), None)
    at = f"sink-{name}"
    if wiki is None or wiki.settings is None:
        return render(422, "wiki", t(STALE_SINKS), at=at, view=view)
    if wiki.home:                           # no box: its pages stay as its settings say
        pages = wiki.settings.pages
    if not wiki.maintains:
        return render(422, "wiki", t(NOT_MAINTAINER, maintainer=wiki.settings.maintainer,
                                     author=view.author), at=at, view=view)
    if name_problem(maintainer):
        return render(422, "wiki", t(BAD_MAINTAINER), at=at, field="maintainer", view=view,
                      **kept)
    # The maintainer joined to its option: a name may start with "-".
    argv = ("wiki", "settings", "--sink", name, f"--maintainer={maintainer}",
            "--accepts", ",".join(accepts), "--pages", "yes" if pages else "no",
            "--agents", "yes" if agents else "no")
    return _start(t(WIKI_SETTINGS_TITLE), one_step(argv), "sinks")


@bp.post("/settings/wiki/<name>/regen")
def regen_wiki(name: str):
    # `spine wiki regen --all`: only the maintainer's wiki that builds pages (the CLI checks
    # both again after pulling the forge's branch). The button asks first: one LLM call a page.
    view = read_settings(app_state().instance)
    wiki = next((w for w in _wikis(view) if w.name == name), None)
    at = f"sink-{name}"
    if wiki is None or wiki.settings is None:
        return render(422, "wiki", t(STALE_SINKS), at=at, view=view)
    if not wiki.maintains:
        return render(422, "wiki", t(NOT_MAINTAINER, maintainer=wiki.settings.maintainer,
                                     author=view.author), at=at, view=view)
    if not wiki.settings.pages:
        return render(422, "wiki", t(NO_PAGES_BUILT), at=at, view=view)
    argv = ("wiki", "regen", "--sink", name, "--all")
    return _start(t(WIKI_REGEN_TITLE), one_step(argv), "sinks")


@bp.post("/settings/wiki/<name>/remove")
def remove_wiki(name: str):
    # Its token file and working copy stay, and its connection when another sink names it
    # (_drop_sink). The core refuses what breaks its rules (a summary
    # bank needs a wiki); the home wiki goes only without [enrich] (with it, the app would set
    # it up again; without, every run would skip it).
    def change(doc) -> None:
        table = _named_sink(_existing_tables(doc, "sinks"), name, "wiki")
        if table.get("home") is True and "enrich" in doc:
            raise ConfigRejected(t(NO_HOME_REMOVAL))
        _drop_sink(doc, "wiki", name)

    return _edit("wiki", change, {}, at=f"sink-{name}") or saved("wiki", "removed")


# --- the Hindsight banks -------------------------------------------------------------------------

@bp.post("/settings/hindsight")
def save_hindsight():
    form = flask.request.form
    name = form.get("name", "").strip()
    original = form.get("original_name", "").strip()
    url, bank = form.get("url", "").strip(), form.get("bank", "").strip()
    content = form.get("content", "").strip() or "chat"
    # The box says "do not create the bank": unticked (sent as nothing) is the default.
    no_create_bank = "no_create_bank" in form
    # A box per source (async_sources), in the order of EVENT_SOURCES; a name the core does not
    # know is written as sent, and the core refuses it. Only a page that showed the boxes sends
    # async_editable: an unticked box sends nothing, so a save from a page without them keeps
    # the key as written.
    sent = dict.fromkeys(source.strip() for source in form.getlist("async_sources"))
    sent.pop("", None)
    async_sources = (tuple(s for s in EVENT_SOURCES if s in sent)
                     + tuple(s for s in sent if s not in EVENT_SOURCES))
    async_editable = form.get("async_editable") == "1"
    api_key = form.get("api_key", "").strip()       # never logged, never shown again
    with_author = "with_author" in form
    routing = _Routing.of(form)
    kept = dict(name=form.get("name", ""), original_name=original,
                url=masked_url(url), bank=bank, content=content,
                no_create_bank=no_create_bank, async_sources=async_sources,
                with_author=with_author, **routing.kept())

    at = f"sink-{original}" if original else "hindsight-new"

    def refused(message: str, field: str = "") -> tuple[str, int]:
        return render(422, "hindsight", _secret_not_kept(message, api_key, "key"), at=at,
                      field=field, **kept)

    if original and name != original:
        return refused(t(NAME_KEPT), "name")
    if not NAME.fullmatch(name):
        return refused(bad_name(name), "name")
    instance = app_state().instance
    names = tag_names(instance.config_path)
    secret = {}                 # the secret file of the connection saved

    def change(doc) -> None:
        table = (_named_sink(_existing_tables(doc, "sinks"), original, "hindsight")
                 if original else None)
        table, connection_name = _saved_sink(doc, "hindsight", table, original, name, {})
        connection = named_tables(doc, "hindsight")[connection_name]
        # The core checks them (content = "summary" needs a wiki, with_author an author).
        connection["url"] = url
        table.update({"bank": bank, "content": content})
        if no_create_bank:
            table["create_bank"] = False
        else:
            table.pop("create_bank", None)        # the default: no key
        if async_editable and async_sources:
            table["async_sources"] = list(async_sources)   # chats and summaries alike
        elif async_editable:
            table.pop("async_sources", None)      # none ticked: no key
        routing.apply(table, names)
        if with_author:
            table["with_author"] = True       # the core checks the top-level author
        else:
            table.pop("with_author", None)
        secret["name"] = hindsight_key_name(connection_name)
        name_secret(connection, "token", secret["name"], bool(api_key), instance)

    response = _edit("hindsight", change, kept, typed=api_key, what="key", at=at)
    if response is not None:
        return response
    if api_key:
        try:
            write_secret(instance, secret["name"], api_key)
        except OSError as exc:
            return refused(t("settings.secret.key_not_saved", reason=os_reason(exc)))
    return saved("hindsight", item=name)


@bp.post("/settings/hindsight/<name>/remove")
def remove_hindsight(name: str):
    def change(doc) -> None:
        _named_sink(_existing_tables(doc, "sinks"), name, "hindsight")
        _drop_sink(doc, "hindsight", name)

    return _edit("hindsight", change, {}, at=f"sink-{name}") or saved("hindsight", "removed")


# --- the tags of the sinks ----------------------------------------------------------------------

@bp.post("/settings/sinks/<name>/tags/take-in")
def take_in_tags(name: str):
    # Only this wiki's `tags`: the core refuses what breaks the coverage rule (a home wiki
    # filtered by hand), its message stands at the card.
    sent = tuple(flask.request.form.getlist("tags"))
    view = read_settings(app_state().instance)
    wiki = next((w for w in _wikis(view) if w.name == name), None)
    if wiki is None or not sent or sent != wiki.missing_tags:
        return render(422, "wiki", t(STALE_SINKS), at=f"sink-{name}", view=view)

    def change(doc) -> None:
        _written_tags(_named_sink(_existing_tables(doc, "sinks"), name, "wiki"),
                      wiki.tags).extend(sent)

    return _edit("wiki", change, {}, at=f"sink-{name}") or saved("wiki")


@bp.post("/settings/sinks/<name>/tags/remove")
def remove_tags(name: str):
    sent = tuple(flask.request.form.getlist("tags"))
    view = read_settings(app_state().instance)
    # A sink gone meantime has no card of its own: the message stands at the wikis'.
    section, sink = next(((section, sink)
                          for section, sinks in (("wiki", _wikis(view)),
                                                 ("hindsight", view.hindsight))
                          for sink in sinks if sink.name == name), ("wiki", None))
    if sink is None or not sent or sent != sink.stale_tags:
        return render(422, section, t(STALE_SINKS), at=f"sink-{name}", view=view)

    def change(doc) -> None:
        # the card's provider
        table = _named_sink(_existing_tables(doc, "sinks"), name, section)
        tags = _written_tags(table, sink.tags)
        for i in reversed(range(len(tags))):
            if tags[i] in sent:
                del tags[i]
        if not tags:                    # no filter: the sink takes every tag
            del table["tags"]
            table.pop("include_untagged", None)

    return _edit(section, change, {}, at=f"sink-{name}") or saved(section, "tags_removed")


# --- what the forms share ------------------------------------------------------------------------

def suggested_name(name: str) -> str | None:
    """A sink name NAME takes, built from the refused `name`, or None: lowercased, ä/ö/ü/ß as
    ae/oe/ue/ss, each run of other characters as one "_", without digits and "_" at the start
    and "_" at the end, cut to 40 characters (and a "_" left at the end dropped)."""
    text = _NOT_IN_NAME.sub("_", name.lower().translate(_UMLAUTS))
    text = text.lstrip("0123456789_").rstrip("_")[:40].rstrip("_")
    return text if NAME.fullmatch(text) else None


def bad_name(name: str) -> str:
    """The message for the sink name `name` that NAME refuses: the rule, and a valid name built
    from it where there is one."""
    suggestion = suggested_name(name)
    rule = t(NAME_RULE)
    if suggestion is None:
        return rule
    return f"{rule} {t('settings.sinks.errors.for_example', name=suggestion)}"


def _unknown_forge() -> str:
    """The message for a forge the core does not know, naming the forges of FORGE_CHOICES."""
    return t("settings.sinks.errors.unknown_forge",
             forges=either([name for _, name in FORGE_CHOICES]))


def either(names: list[str]) -> str:
    """`names` as a list to choose from: one name as it is, more with the last joined by "or"
    ("Forgejo or GitLab")."""
    *head, last = names
    return t("settings.sinks.either", items=", ".join(head), last=last) if head else last


def _named_sink(sinks, name: str, provider: str) -> dict:
    """The table [sinks.`name`] of `provider` among `sinks` (named_tables); _Stale when there is
    none."""
    table = sinks.get(name)
    if not isinstance(table, dict) or table.get("provider") != provider:
        raise _Stale
    return table


def _written_tags(table: dict, shown: tuple[str, ...]) -> list:
    """The `tags` array of the sink `table`, itself (changing it changes the document); _Stale
    unless it holds `shown`, the filter the page's tags were computed from."""
    tags = table.get("tags")
    if not isinstance(tags, list) or list(tags) != list(shown):
        raise _Stale
    return tags


def _saved_sink(doc, provider: str, table: dict | None, original: str, name: str,
                new_keys: dict) -> tuple[dict, str]:
    """(the sink's table, the name of its connection) that a form of `provider` ("wiki",
    "hindsight") saves into: `table` is the sink [sinks.`original`] the form edits, None for a
    new one. A new sink is [sinks.`name`] with `new_keys` and a reference to a new connection of
    its name (_refuse_connection_taken), set before the sink (a file without either names the
    connection first); a name another sink has is refused. An existing one keeps its name (the
    forms refuse another: NAME_KEPT) and the connection it names."""
    key = CONNECTIONS[provider]
    if table is None:
        _refuse_taken(_existing_tables(doc, "sinks"), name)
        _refuse_connection_taken(doc, key, name)
        set_named(doc, key, name, {})
        set_named(doc, "sinks", name, {"provider": provider, provider: name, **new_keys})
        return _existing_tables(doc, "sinks")[name], name
    connection = _reference(table, provider, original)
    if table.get(provider) != connection:
        table[provider] = connection
    if connection not in _existing_tables(doc, key):    # named, but missing: the form makes it
        set_named(doc, key, connection, {})
    return table, connection


def _reference(table: dict, provider: str, name: str) -> str:
    """The connection the sink [sinks.`name`] `table` names by its key `provider`; the sink's
    own name when it names none (the form makes it). One that is no string is the core's
    refusal."""
    connection = table.get(provider, name)
    if not isinstance(connection, str):
        raise ConfigRejected.coded("config.not_a_string", where=f"[sinks.{name}]:", key=provider)
    return connection


def _existing_tables(doc, key: str):
    """The tables [`key`.<name>] of `doc` (named_tables: the sinks, the connections); {} without
    `key`, which a look alone does not start."""
    return named_tables(doc, key) if key in doc else {}


def _named_elsewhere(sinks, provider: str, connection: str, name: str) -> bool:
    """Whether a sink of `sinks` other than [sinks.`name`] names `connection` by its key
    `provider`."""
    return any(table.get(provider) == connection for other, table in sinks.items()
               if other != name)


def _drop_sink(doc, provider: str, name: str) -> None:
    """Take [sinks.`name`] of `provider` out of `doc`, and the connection it names unless another
    sink names it too; an empty [sinks] or connections key goes as well (drop_named)."""
    sinks = _existing_tables(doc, "sinks")
    connection = sinks[name].get(provider)
    shared = _named_elsewhere(sinks, provider, connection, name)
    drop_named(doc, "sinks", name)
    if isinstance(connection, str) and not shared:
        drop_named(doc, CONNECTIONS[provider], connection)


def _refuse_taken(sinks, name: str) -> None:
    """ConfigRejected when a sink of `sinks` has the name `name` (a new one's) already."""
    if name in sinks:
        raise ConfigRejected(t("settings.sinks.errors.taken", name=name))


def _refuse_connection_taken(doc, key: str, name: str) -> None:
    """ConfigRejected when `doc` has a connection [`key`.`name`] already: a sink that took it as
    its own would overwrite it (written by hand, maybe for another program)."""
    if name in _existing_tables(doc, key):
        raise ConfigRejected(t("settings.sinks.errors.connection_taken",
                               table=f"[{key}.{name}]"))


@dataclass(frozen=True)
class _WikiInput:
    """The fields of the form Wiki but the token, as sent: what goes into the wiki's sink table
    and its connection, and the tag filter and its other routing fields (`routing`)."""
    name: str                   # "" when sent blank: NAME refuses it
    original: str               # the name of the wiki the form edits; "" for a new one
    forge: str | None           # None from a page without the field: the wiki's forge
    web_url: str
    branch: str
    language: str | None        # None from a page without the field (no pages): kept as it is
    page_rules: dict            # the fields of PAGE_RULE_KEYS sent, stripped
    routing: _Routing
    init_pages: bool            # the box of its topic pages, for a new working copy
    init_accepts: tuple[str, ...] | None  # its boxes of what it accepts (_sent_accepts), too
    raw_name: str               # the name and the branch as typed, for a refused form
    raw_branch: str
    raw_language: str | None

    @classmethod
    def of(cls, form) -> _WikiInput:
        forge, language = form.get("forge"), form.get("language")
        return cls(name=form.get("name", "").strip(),
                   original=form.get("original_name", "").strip(),
                   forge=forge.strip() if forge is not None else None,
                   web_url=form.get("web_url", "").strip(),
                   branch=form.get("branch", "").strip() or DEFAULT_BRANCH,
                   language=language.strip() if language is not None else None,
                   page_rules={key: form[key].strip() for key in PAGE_RULE_KEYS if key in form},
                   routing=_Routing.of(form), init_pages="init_pages" in form,
                   init_accepts=_sent_accepts(form),
                   raw_name=form.get("name", ""), raw_branch=form.get("branch", ""),
                   raw_language=language)

    def kept(self) -> dict:
        """The inputs of a refused form, as the page fills them in again: never a URL that may
        hold a password (a web_url with an "@")."""
        return dict(name=self.raw_name, original_name=self.original, forge=self.forge or "",
                    web_url=masked_url(self.web_url),
                    branch=self.raw_branch,
                    language=self.raw_language, **self.page_rules,
                    init_pages=self.init_pages,
                    init_accepts=(INIT_ACCEPTS if self.init_accepts is None
                                  else self.init_accepts),
                    **self.routing.kept())

    def bad_page_rule(self) -> str | None:
        """The first page rule sent that is neither empty nor a whole number (digits only);
        None when there is none."""
        return next((key for key, given in self.page_rules.items()
                     if given and not _DIGITS.fullmatch(given)), None)

    def write(self, table, connection, *, new: bool) -> None:
        """Set the form's keys in the wiki's sink `table` and its `connection` (`new`: a new
        wiki); their other keys (repo, the thresholds, description, …, by hand) stay as they
        are. The remote goes into the connection: the core checks web_url by the forge written
        (a page without the field keeps an existing wiki's forge, a new wiki gets NEW_FORGE);
        web_url is the one address, git clones web_url + ".git" (spine.wiki.forge.clone_url)."""
        values = {"forge": self.forge or NEW_FORGE, "web_url": self.web_url,
                  "branch": self.branch}
        if self.forge is None and not new:
            del values["forge"]
        connection.update(values)
        if "repo" not in table:
            table["repo"] = f"wikis/{self.name}"
        if self.language:
            table["language"] = self.language
        elif self.language is not None:
            table.pop("language", None)     # "as the summaries": [enrich] language
        # The page rules sent (bad_page_rule checked them): an empty one goes; the core checks
        # the range.
        for key, given in self.page_rules.items():
            if given:
                table[key] = int(given)
            else:
                table.pop(key, None)


@dataclass(frozen=True)
class _Routing:
    """The fields both sink forms have (wiki and Hindsight): which chats the sink takes and how,
    as sent."""
    approval: str               # "auto" (also when absent) or as sent; the core checks it
    tags: tuple[str, ...]       # the tags ticked, in the form's order, each once
    include_untagged: bool
    tags_editable: bool         # the page showed the tag boxes unlocked (tags_editable=1)

    @classmethod
    def of(cls, form) -> _Routing:
        tags = (tag.strip() for tag in form.getlist("tags"))
        return cls(approval=form.get("approval", "").strip() or "auto",
                   tags=tuple(dict.fromkeys(tag for tag in tags if tag)),
                   include_untagged="include_untagged" in form,
                   tags_editable=form.get("tags_editable") == "1")

    def kept(self) -> dict:
        """The inputs of a refused form, as the page fills them in again."""
        return dict(approval=self.approval, tags=self.tags,
                    include_untagged=self.include_untagged)

    def apply(self, table, names: tuple[str, ...] | None) -> None:
        """Set them in the sink `table`; `names` is the tag list (tag_names)."""
        table["approval"] = self.approval     # written as it is ("auto" too), like the banks'
        _set_filter(table, self.tags, self.include_untagged, names, self.tags_editable)


def _set_filter(table, tags: tuple[str, ...], include_untagged: bool,
                names: tuple[str, ...] | None, editable: bool) -> None:
    """Set the tag filter of the sink `table` (R4): `tags` as ticked, none ticked = every
    tag (no `tags`), `include_untagged` only with a filter (without one the sink takes the chats
    without a tag anyway). A tag must be in the tag list `names`, or (written by hand) in the
    table's `tags` already: the core checks the tags only when it runs. Without a valid tag list
    (`names` None) the form's filter is locked: the table's keys stay as they are, and tags or
    include_untagged sent anyway are refused. So it is for a form whose page showed the boxes
    locked (not `editable`: it sends no tags_editable), even when the list is valid by now: its
    save sends no tags, and dropping the filter written by hand would give the sink every chat."""
    if names is None or not editable:
        if tags or include_untagged:
            raise ConfigRejected(t(NO_TAG_LIST))
        return
    written = table.get("tags")
    known = set(names) | set(written if isinstance(written, list) else ())
    unknown = [tag for tag in tags if tag not in known]
    if unknown:
        raise ConfigRejected(t("settings.sinks.errors.unlisted_tags", tags=", ".join(unknown)))
    if not tags:
        table.pop("tags", None)
        table.pop("include_untagged", None)
        return
    table["tags"] = list(tags)
    if include_untagged:
        table["include_untagged"] = True
    else:
        table.pop("include_untagged", None)
