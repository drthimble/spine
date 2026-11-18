"""The settings page (spec §5.7, §5.8): the sections of spine.toml with a form each, and "Prüfen"
per section. A form changes its section through config_edit.edit_config, so whatever the core's
load_config accepts is saved and anything else is refused with its message; a refusal renders
the page with 422, the message at the section and the inputs kept (never a secret: the message
says a secret typed in is not saved); a save goes back to the page with `?saved=<section>`
(`uploaded=`, `removed=`), which says so at the section. Uploads land in the folder of their
source only, one file or several at once (every name is checked first: one that misses the
pattern saves none). A source of claude.ai's official export (claude-chat-export) also takes the
export's manifest: the page then lists its links to the chat files at the source
(manifest_links), the manifest is never stored. A secret goes into a file of its own under
secrets/ once spine.toml took the change that names it (Ruling B3-R3); its value is never shown,
logged or put back into a form.
"Prüfen" runs `spine check` as a job of the runner, shown in the run panel of the page. Saving a
new language model (a new [enrich], another base_url or model) takes the old model's ways to turn
thinking off out of extra_body and starts its "Prüfen" by itself (`?checking=enrich`;
`?unchecked=enrich` while a job runs). Every save of the language model sets up the home wiki as
well (home_wiki.ensure_home_wiki), as the start does; a message of it, or an error it raises,
goes into the log, the card says so (`&error=home`).

Each section is a card that folds (<details>, no JavaScript): closed it shows its title and one line
of state. A card is open where the setup still needs something (needs_attention), where a form was
refused or just saved (`?saved=` and the like), and where the address names it as `?open=<card>`:
a link to a card's #anchor names it so as well, since the browser never sends the anchor. Within the
Wiki and Hindsight cards each sink's form folds under "Ändern", the form that adds one as well; it
is open once refused, and after a save of the sink the address names (`&item=<name>`).

Wiki and Hindsight are [[sink]] entries. The home wiki (`home = true`) is local, without a forge and
without pages: the app sets it up itself (spine_app.home_wiki), and "Entfernen" takes it out only
while there is no [enrich] (with one, the app would set it up again). The form "Wiki" writes a
further wiki, always with a forge (the one chosen, Forgejo or GitLab: a form without the field keeps
the wiki's, a new wiki gets Forgejo), never `home`, and its working copy below wikis/; `spine wiki
init --sink <name>` makes that, as a job: a clone, or for a wiki without a forge a git repository. A
wiki without a forge is shown, checked and given its working copy, but has no form. A form names the
sink it edits by `original_name` and changes only the keys it has fields for. Renaming a sink keeps
its repo and the secret file it
names (both are tied to what is there already); a secret typed in goes into the file of the new
name. Both forms set the approval, the area filter (`tags`, `include_untagged`: _set_filter checks
the areas against the area list, which the core does only when it runs) and "mit Autor"; the
name that "mit Autor" sends is the top-level `author` of the card "Autor", one for every sink
(plan E4, R6).

The card "Rohdaten" switches the raw-file archive: its box writes [archive] with ARCHIVE_FOLDER
(and makes the folder) or takes the table out; a table written by hand stays as it is, and the
archive on disk is never touched (save_archive).

The areas the wikis bring along (their _meta/areas.txt) have two buttons at the sinks' rows, each
sending the areas the page showed: "Aufnehmen" adds those of a wiki's own list that its filter
lacks (WikiForm.missing_areas) to the end of its `tags`, "Entfernen" takes from a sink's `tags` the
areas in no list (stale_areas), and the filter with include_untagged when none is left. Both
compute the areas anew first: other ones than shown (another tab, a changed file) are STALE_SINKS.
The home wiki has neither: its filter exists only by hand, the app never edits it.

The card "Sicherung" downloads the whole SSOT: `spine backup` writes it into a file of its own
below BACKUP_TMP of the instance, waited for in the request (actions.run_spine, BACKUP_TIMEOUT: one
SQLite copy of a local file), and the page sends that file as spine-<date>.db and removes it once
the response is closed; copies an app left (it ended mid-download) go when the app is made. The
core's refusal stands at the card (422). Refused while a job runs.
Its "Wiederherstellen" takes a backup as an upload into RESTORE_DIR/RESTORE_FILE of the instance (an
earlier one is replaced) and shows the preview of `spine restore` (run_spine, RESTORE_TIMEOUT) on a
page of its own (restore.html), whose "Endgültig wiederherstellen" starts `spine restore <file>
--yes` as a job (actions.restore_plan, which removes the file after it). A refusal of the core
stands at the card, the file removed. The uploaded file is an old SSOT in full, chats deleted since
included: the job, a refusal and the preview's "Abbrechen" (cancel_restore, which also takes the
file a cancelled job left) remove it, and the app's start removes RESTORE_DIR (a preview left
without either button) and the copy a killed restore job left beside the SSOT
(_remove_restore_leftovers). Upload, confirmation and "Abbrechen" are refused while a job runs
(it may be the restore reading the file); a confirmation so refused removes the file (its preview may be
stale by then). An upload above MAX_CONTENT_LENGTH says so at this card (too_large)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import date
from fnmatch import fnmatchcase
from pathlib import Path
from typing import IO

import flask
from werkzeug.utils import secure_filename

from spine.backup import remove_restore_leftovers
from spine.enrich.areas import AreaListError, load_areas
from spine.enrich.thinking import strip_ways
from spine.normalizer import NORMALIZERS
from spine.wiki.forge import DEFAULT_BRANCH, FORGES
from spine_app.actions import Busy, Plan, Runner, one_step, restore_plan, run_spine
from spine_app.config_edit import (ConfigRejected, append_table, edit_config, keep_only,
                                   new_hidden_file, tables, write_secret, write_text_file)
from spine_app.home_wiki import ensure_home_wiki
from spine_app.instance import Instance
from spine_app.queries.settings import (AREAS_FILE, ENRICH_KEY_NAME, FORMAT_NAMES, GERMAN,
                                        MAIN_FORMATS, OLDER_FORMATS, READ_IN_PLACE,
                                        SettingsView, area_names, hindsight_key_name,
                                        instance_folder, named_file_is_set, non_empty_file,
                                        read_settings, thinking_ways, wiki_token_name)
from spine_app.queries.overview import load_checked, ssot_path
from spine_app.settings import MAX_ENRICH_BATCH
from spine_app.thinking import check_enrich_plan
from spine_app.web.routes import JOB_ERRORS, NEW_FORGE, forge_name, run_context

log = logging.getLogger(__name__)

# The path of a new source: every format but READ_IN_PLACE reads a folder of the instance
# (instance_folder, created on saving) and gets its files by upload only, so the form takes no
# path for it; Claude Code is read where it keeps its transcripts, below its config folder:
# CLAUDE_CONFIG_DIR where set and not empty, else ~/.claude, or in the folder "Anderer Ordner…"
# names.
INSTANCE_FOLDERS = tuple(instance_folder(fmt) for fmt in FORMAT_NAMES if fmt not in READ_IN_PLACE)
CLAUDE_CONFIG_ENV = "CLAUDE_CONFIG_DIR"
NO_FORMAT = "Bitte eine Quelle wählen."
NO_OTHER_FOLDER = ("Einen anderen Ordner gibt es nur bei Claude Code; die übrigen Quellen bekommen "
                   "ihre Dateien per „Datei hinzufügen“.")

# The official claude.ai export: its manifest (member-manifest-*.json, sent by e-mail) names a
# download link per file. "Manifest hochladen" reads it (never stores it) and lists the links of
# the chat files, the entries of EXPORT_CATEGORY; only links to EXPORT_LINK are shown, as the
# file is the user's upload and its links open in the browser.
EXPORT_FORMAT = "claude-chat-export"
EXPORT_CATEGORY = "conversations"
EXPORT_LINK = "https://claude.ai/export/"
MANIFEST_LIMIT = 64 * 1024      # the real manifest has a few hundred bytes per file
NO_MANIFEST = "Das ist keine Manifest-Datei des claude.ai-Exports."
NO_CHAT_FILES = "Das Manifest nennt keine Chat-Dateien (conversations)."
MANIFEST_TOO_LARGE = "Die Manifest-Datei ist zu groß."
NOT_AN_EXPORT = "Ein Manifest gehört zu einer Quelle im Format claude-chat-export."
NO_FILE = "Bitte eine Datei wählen."

# The folder of the raw-file archive the card "Rohdaten" writes into a new [archive] (relative:
# anchored to the folder of spine.toml, as the core does).
ARCHIVE_FOLDER = "knowledge/archive"

# The console script of claude-chat, a static file of the app (so in the wheel): the row of such
# a source shows it to copy ("Skript zum Kopieren"). Read at each render, from the app's static
# folder; a missing file fails the page, as the wheel would lack it.
CONSOLE_FORMAT = "claude-chat"
CONSOLE_SCRIPT = "claude_chat_export.js"


def claude_code_files() -> dict[str, str]:
    """Where Claude Code keeps its transcripts ("projects") and its settings ("settings"), and
    the CLAUDE_CONFIG_DIR that says so ("config_dir", "" for ~/.claude); read from the
    environment at each call (a render, a save), never at import."""
    config_dir = os.environ.get(CLAUDE_CONFIG_ENV, "")
    if not config_dir:
        return {"config_dir": "", "projects": "~/.claude/projects",
                "settings": "~/.claude/settings.json"}
    return {"config_dir": config_dir, "projects": os.path.join(config_dir, "projects"),
            "settings": os.path.join(config_dir, "settings.json")}


def upload_limit() -> str:
    """The app's MAX_CONTENT_LENGTH for the page: "512 MB", or in bytes below one MB."""
    limit = flask.current_app.config["MAX_CONTENT_LENGTH"]
    return f"{limit // 2**20} MB" if limit >= 2**20 else f"{limit} Bytes"


def suggested_paths() -> dict[str, str]:
    """The path a new source of each format gets when no other folder is given."""
    return {**{fmt: instance_folder(fmt) for fmt in FORMAT_NAMES if fmt not in READ_IN_PLACE},
            "claude-code": claude_code_files()["projects"]}


def _console_script() -> str:
    """The console script as the app ships it (CONSOLE_SCRIPT in its static folder)."""
    return Path(flask.current_app.static_folder, CONSOLE_SCRIPT).read_text(encoding="utf-8")


# "Prüfen" of a section that is no sink: its title and the argv of `spine`. That of the language
# model is a job of its own (check_enrich_plan), which writes what its check found into
# spine.toml; saving a new [enrich], base_url or model starts it as well (save_enrich).
CHECKS = {"sources": ("Prüfen: Quellen", ("check", "--sources"))}
ENRICH_CHECK_TITLE = "Prüfen: Sprachmodell"

# The confirmation of a saved form: the redirect names the message by its parameter and the
# section by its value; the page shows it for a known section only (no text of the address goes
# into the page). [app] has its form in the card of the language model.
SECTIONS = ("sources", "archive", "areas", "enrich", "app", "author", "wiki", "hindsight")
DONE = {"saved": "Gespeichert.", "uploaded": "Datei hochgeladen.", "removed": "Entfernt.",
        "areas_removed": "Bereiche entfernt.",      # at a sink's card: its areas, not the sink
        "checking": "Gespeichert. Das Sprachmodell wird jetzt geprüft.",
        "unchecked": "Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade ein Lauf "
                     "läuft; drück später auf Prüfen."}
CARD = {"app": "enrich"}
# The messages of `?error=<code>`: those of a job a save would have started, and that the home
# wiki cannot be set up (save_enrich; why stands in the log). A saved card shows it, else the top.
ERRORS = {**JOB_ERRORS,
          "home": "Die eigene Wiki lässt sich nicht anlegen; der Grund steht in logs/app.log. "
                  "Die App versucht es beim nächsten Start wieder."}
# The cards of the page, in its order; `?open=<card>` opens one of these.
CARDS = ("sources", "archive", "areas", "enrich", "author", "wiki", "hindsight", "backup")

# The card "Sicherung": the folder of the instance where `spine backup` writes the download (a
# file of its own per request), and how long the page waits for it.
BACKUP_TMP = "backup-tmp"
BACKUP_TIMEOUT = 600
# Its "Wiederherstellen": where the upload lands (one at a time), how long the page waits for the
# preview, the job's title, and the last line of a preview (the core's `restore` without --yes).
RESTORE_DIR = "restore"
RESTORE_FILE = "upload.db"
RESTORE_TIMEOUT = 120
RESTORE_TITLE = "Wiederherstellen"
RESTORE_ASK = "re-run with --yes to restore"
NO_UPLOAD = ("Es liegt keine hochgeladene Sicherung vor: Bitte die Datei noch einmal hochladen "
             "und die Vorschau prüfen.")

NO_AREAS = ("Zuerst die Bereiche speichern (Abschnitt „Bereiche“): Ohne gültige Bereichsdatei "
            f"{AREAS_FILE} lehnt der Kern das Sprachmodell ab.")
_DIGITS = re.compile(r"[0-9]+")

STALE = ("Die Quellen in der spine.toml haben sich inzwischen geändert. "
         "Bitte die Seite neu laden und es noch einmal versuchen.")
STALE_SINKS = ("Die Wikis und Banken in der spine.toml haben sich inzwischen geändert. "
               "Bitte die Seite neu laden und es noch einmal versuchen.")

# A sink's name in the forms. The rule is this narrow because the name goes into the name of the
# sink's secret file and into a wiki's branch; a refusal says the rule, not why (bad_name).
SINK_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
NAME_RULE = ("Der Name darf nur Kleinbuchstaben, Ziffern und Bindestriche enthalten, nicht mit "
             "einem Bindestrich beginnen und höchstens 40 Zeichen lang sein.")
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_NOT_IN_NAME = re.compile(r"[^a-z0-9-]+")
# A refused form never fills a secret in again: what its message adds when one was typed in, by
# the secret's word on the page (_secret_not_kept).
_NOT_KEPT = {"Token": "Das eingegebene Token ist nicht gespeichert; gib es beim nächsten "
                      "Speichern noch einmal ein.",
             "Schlüssel": "Der eingegebene Schlüssel ist nicht gespeichert; gib ihn beim "
                          "nächsten Speichern noch einmal ein."}
DEFAULT_WIKI = "wiki"
# A wiki's `mode` that the Publisher takes when there is none: the form writes no `mode` for it.
DIRECT = "direct_write"
WIKI_INIT_TITLE = "Arbeitskopie anlegen"
NO_HOME_REMOVAL = ("Die eigene Wiki bleibt: Sie ist die Heimat deiner Zusammenfassungen, die "
                   "weiteren Wikis und die Banken kopieren aus ihr. Nimmt man sie von Hand aus der "
                   "spine.toml, legt die App sie beim nächsten Start wieder an.")
NO_LOCAL_EDIT = ("Diese Wiki hat keine Forge: Das Formular richtet Wikis mit einer Forge (Forgejo "
                 "oder GitLab) ein; eine Wiki ohne Forge ändert man von Hand in der spine.toml.")
# The forges of the wiki form, (key, name) in the order of the field: those the core knows.
FORGE_CHOICES = tuple((key, forge_name(key)) for key in sorted(FORGES))
UNKNOWN_FORGE = ("Unbekannte Forge: Die App richtet Wikis mit "
                 + " oder ".join(name for _, name in FORGE_CHOICES) + " ein.")
NO_AUTHOR = ("Bitte einen Namen angeben. Ohne Autor: „Entfernen“ (geht, solange kein Ziel "
             "„mit Autor“ hat).")
NO_AREA_LIST = ("Ein Bereichsfilter braucht eine gültige Bereichsliste: zuerst die Bereiche "
                "speichern (Abschnitt „Bereiche“).")
NO_MANUAL_RENAME = ("Die Freigaben hängen am Namen: Ein Eintrag mit „Freigabe: durch mich“ lässt "
                    "sich nicht umbenennen, unter einem neuen Namen wären alle Chats wieder offen. "
                    "Für einen neuen Namen einen neuen Eintrag anlegen und seine Chats neu "
                    "freigeben.")


class _Stale(Exception):
    """The [[knowledge]] entry a form names is no longer at its place."""


class _NameTaken(Exception):
    """The upload's name is taken, and no other name would match the source's pattern."""


def blueprint(instance: Instance, *, runner: Runner) -> flask.Blueprint:
    """The blueprint `settings` of `instance`; "Prüfen" runs on `runner`."""
    settings = flask.Blueprint("settings", __name__)
    config_path = instance.config_path
    _remove_copies(instance.home / BACKUP_TMP)
    _remove_copies(instance.home / RESTORE_DIR)
    _remove_restore_leftovers(config_path)

    def render(status: int = 200, section: str | None = None, message: str | None = None, *,
               export: _ExportLinks | None = None, **inputs: str) -> tuple[str, int]:
        """The page; with `section`, `message` stands at it and `inputs` fill its form again,
        else the confirmation of a saved form, if the address has one. `export` is what a
        manifest gave: its links stand at their source, in the card "Quellen", shown open."""
        view = read_settings(instance)
        run_part = run_context(runner.current(), "settings")
        args = flask.request.args
        errors = {section: message} if section else {}
        done = {} if section else _confirmations(args)
        error = None if section else ERRORS.get(args.get("error", ""))
        # The message of the save stands at its card (the first one confirmed), else at the top.
        saved_card = next(iter(done), None)
        notes = {saved_card: error} if error and saved_card else {}
        asked = [*args.getlist("open"), *(["sources"] if export else [])]
        return flask.render_template(
            "settings.html", view=view, config_path=config_path, format_names=FORMAT_NAMES,
            main_formats=MAIN_FORMATS, older_formats=OLDER_FORMATS,
            suggested=suggested_paths(), claude_code=claude_code_files(),
            areas_file=AREAS_FILE, key_name=ENRICH_KEY_NAME,
            german=GERMAN, max_batch=MAX_ENRICH_BATCH, forges=FORGE_CHOICES, new_forge=NEW_FORGE,
            errors=errors, inputs={section: inputs} if section else {}, done=done,
            opened=open_cards(view, errors, done, asked),
            item="" if section else args.get("item", ""),
            checks_locked=view.config_error is not None or run_part["running"],
            export_format=EXPORT_FORMAT, export_index=export.index if export else None,
            export_links=export.links if export else [],
            export_dropped=export.dropped if export else 0,
            console_format=CONSOLE_FORMAT, console_script=_console_script(),
            upload_limit=upload_limit(),
            error=None if notes else error, notes=notes, **run_part), status

    def saved(section: str, done: str = "saved", item: str = "",
              error: str = "") -> flask.Response:
        """Back to the page at the card of `section`, which says DONE[done] there; `item` names
        the sink whose form was saved (its form "Ändern" stays open), `error` an ERRORS code: a
        job the save would have started, or the home wiki it could not set up."""
        args = {done: section}
        if item:
            args["item"] = item
        if error:
            args["error"] = error
        return flask.redirect(flask.url_for("settings.page", **args,
                                            _anchor=CARD.get(section, section)), code=303)

    @settings.get("/settings")
    def page():
        return render()

    @settings.post("/settings/sources/add")
    def add_source():
        # A path is given only under "Anderer Ordner…", which is Claude Code's alone: any other
        # format reads its folder of the instance. The same format with the same path twice
        # (an entry written by hand as well) is refused: it would read the same files twice.
        fmt = flask.request.form.get("format", "").strip()
        given = flask.request.form.get("path", "")
        if fmt not in FORMAT_NAMES:
            return render(422, "sources", NO_FORMAT, format=fmt, path=given)
        if given.strip() and fmt not in READ_IN_PLACE:
            return render(422, "sources", NO_OTHER_FOLDER, format=fmt, path=given)
        path = given.strip() or suggested_paths()[fmt]
        if path.startswith("~"):
            path = os.path.expanduser(path)

        def change(doc) -> None:
            if any(entry.get("format") == fmt and entry.get("path") == path
                   for entry in tables(doc, "knowledge")):
                raise ConfigRejected(f"{FORMAT_NAMES[fmt]} ist schon eingetragen.")
            if path in INSTANCE_FOLDERS:
                # Once the file could be read, before the core's check: a folder left by a
                # refused save is empty and harmless.
                try:
                    (config_path.parent / path).mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise ConfigRejected(f"Der Ordner {path} lässt sich nicht anlegen: "
                                         f"{exc.strerror or exc}") from None
            append_table(doc, "knowledge", {"path": path, "format": fmt})

        try:
            edit_config(config_path, change)
        except ConfigRejected as exc:
            return render(422, "sources", str(exc), format=fmt, path=given)
        except OSError as exc:
            return render(422, "sources", _not_saved(exc), format=fmt, path=given)
        return saved("sources")

    @settings.post("/settings/sources/<int:index>/remove")
    def remove_source(index: int):
        expected = flask.request.form.get("path", "")

        def change(doc) -> None:
            entries = doc.get("knowledge")
            if (not isinstance(entries, list) or not 0 <= index < len(entries)
                    or not isinstance(entries[index], dict)
                    or entries[index].get("path") != expected):
                raise _Stale
            if len(entries) == 1:
                del doc["knowledge"]        # no `knowledge = []` left behind
            else:
                del entries[index]

        try:
            edit_config(config_path, change)
        except _Stale:
            return render(422, "sources", STALE)
        except ConfigRejected as exc:
            return render(422, "sources", str(exc))
        except OSError as exc:
            return render(422, "sources", _not_saved(exc))
        return saved("sources", "removed")

    @settings.post("/settings/sources/<int:index>/upload")
    def upload_source(index: int):
        # One file or several (the parts of an export): every name is checked against the
        # source's pattern before any is saved, so a name that misses saves none of them.
        uploads = flask.request.files.getlist("file")   # above MAX_CONTENT_LENGTH: too_large
        view = read_settings(instance)
        source = next((s for s in view.sources if s.index == index), None)
        if source is None or source.path != flask.request.form.get("path"):
            return render(422, "sources", STALE)
        if source.format in READ_IN_PLACE:
            return render(422, "sources", "Diese Quelle wird dort gelesen, wo ihr Programm sie "
                                          "ablegt; die App kopiert keine Dateien hinein.")
        if not source.upload_dir or not source.pattern:
            return render(422, "sources", "Diese Quelle hat keinen Ordner, in den eine Datei "
                                          "kommen könnte.")
        if not uploads or any(not upload.filename for upload in uploads):
            return render(422, "sources", NO_FILE)
        names = [secure_filename(upload.filename) for upload in uploads]
        pattern = source.pattern.rsplit("/", 1)[-1]   # the files directly in the folder
        if not all(fnmatchcase(name, pattern) for name in names):
            return render(422, "sources", f"Die Datei passt nicht zu dieser Quelle: Ihr Name muss "
                                          f"dem Muster {source.pattern} folgen.")
        stored: list[str] = []          # the names the files saved so far got
        for upload, name in zip(uploads, names):
            try:
                stored.append(_save_upload(upload.stream, Path(source.resolved), name,
                                           pattern).name)
            except _NameTaken:
                return render(422, "sources", _stored_before(
                    f"Eine Datei namens {name} liegt schon im Ordner, und diese Quelle liest nur "
                    f"Dateien nach dem Muster {source.pattern}.", stored))
            except OSError as exc:
                return render(422, "sources", _stored_before(
                    f"Die Datei lässt sich nicht speichern: {exc.strerror or exc}", stored))
        return saved("sources", "uploaded")

    @settings.post("/settings/sources/<int:index>/manifest")
    def read_manifest(index: int):
        # Read, never stored: the page lists its links to the chat files at the source.
        upload = flask.request.files.get("manifest")
        view = read_settings(instance)
        source = next((s for s in view.sources if s.index == index), None)
        if source is None or source.path != flask.request.form.get("path"):
            return render(422, "sources", STALE)
        if source.format != EXPORT_FORMAT:
            return render(422, "sources", NOT_AN_EXPORT)
        if upload is None or not upload.filename:
            return render(422, "sources", NO_FILE)
        data = upload.stream.read(MANIFEST_LIMIT + 1)
        if len(data) > MANIFEST_LIMIT:
            return render(422, "sources", MANIFEST_TOO_LARGE)
        try:
            links, dropped = manifest_links(data)
        except _NotAManifest as exc:
            return render(422, "sources", str(exc))
        return render(export=_ExportLinks(index, links, dropped))

    @settings.post("/settings/areas")
    def save_areas():
        given = flask.request.form.get("areas", "")
        text = given.replace("\r\n", "\n").replace("\r", "\n")     # a textarea sends CRLF
        if text and not text.endswith("\n"):
            text += "\n"
        folder = config_path.parent
        try:
            problem = _area_problem(folder, text)
            if problem is None:
                write_text_file(folder / AREAS_FILE, text)
        except OSError as exc:
            return render(422, "areas", f"Die Bereiche lassen sich nicht speichern: "
                                        f"{exc.strerror or exc}", areas=given)
        if problem is not None:
            return render(422, "areas", f"Die Bereiche lassen sich so nicht speichern: {problem}",
                          areas=given)
        return saved("areas")

    @settings.post("/settings/enrich")
    def save_enrich():
        form = flask.request.form
        base_url, model = form.get("base_url", "").strip(), form.get("model", "").strip()
        language = form.get("language", "").strip() or GERMAN
        api_key = form.get("api_key", "").strip()       # never logged, never shown again
        # The inputs for a refusal: never the key, nor a URL that may hold a password.
        kept = dict(base_url="" if "@" in base_url else base_url, model=model,
                    language=form.get("language", ""))

        def refused(message: str) -> tuple[str, int]:
            return render(422, "enrich", _secret_not_kept(message, api_key, "Schlüssel"), **kept)

        try:
            load_areas(config_path.parent / AREAS_FILE)
        except FileNotFoundError:
            return refused(NO_AREAS)
        except (OSError, UnicodeDecodeError, AreaListError) as exc:
            return refused(f"{NO_AREAS} ({exc})")
        key_file = f"secrets/{ENRICH_KEY_NAME}"
        new_model = False               # [enrich] is new, or names another base_url or model

        def change(doc) -> None:
            nonlocal new_model
            values = {"base_url": base_url, "model": model, "language": language,
                      "areas": AREAS_FILE}
            enrich = doc.get("enrich")
            if enrich is None:
                doc["enrich"] = values
                enrich = doc["enrich"]
                new_model = True
            elif not isinstance(enrich, dict):
                raise ConfigRejected("[enrich] must be a table")
            else:
                written = enrich.unwrap()
                if (written.get("base_url"), written.get("model")) != (base_url, model):
                    new_model = True
                    _strip_ways(enrich, config_path.parent)
                enrich.update(values)       # other keys (by hand) stay as they are
            if api_key:
                enrich.pop("api_key_env", None)
                enrich["api_key_file"] = key_file
            elif ("api_key_env" not in enrich
                  and not named_file_is_set(enrich.get("api_key_file"), config_path.parent)
                  and non_empty_file(instance.secrets_dir / ENRICH_KEY_NAME)):
                enrich["api_key_file"] = key_file       # a key file placed by hand

        try:
            edit_config(config_path, change)
        except ConfigRejected as exc:
            return refused(str(exc))
        except OSError as exc:
            return refused(_not_saved(exc))
        if api_key:
            try:
                write_secret(instance, ENRICH_KEY_NAME, api_key)
            except OSError as exc:
                return refused(f"Der Schlüssel lässt sich nicht speichern: "
                               f"{exc.strerror or exc}")
        # With [enrich] there are summaries: their home, as at the start. Its message (or an
        # unforeseen error) goes into the log (the address carries only a code); the model is
        # saved all the same.
        try:
            home = ensure_home_wiki(config_path)
        except Exception:
            log.exception("cannot set up the home wiki")
            home_error = "home"
        else:
            if home is not None:
                log.warning("%s", home)
            home_error = "home" if home is not None else ""
        if not new_model:
            return saved("enrich", error=home_error)
        # "Prüfen" by itself, once spine.toml and the key are written: it finds what turns the
        # new model's thinking off and writes it.
        try:
            runner.start(ENRICH_CHECK_TITLE, check_enrich_plan(config_path))
        except Busy:
            return saved("enrich", "unchecked", error=home_error)
        except OSError as exc:              # Runner.start's log file
            log.error("cannot create the run's log file: %s", exc)
            return saved("enrich", error="log")
        return saved("enrich", "checking", error=home_error)

    @settings.post("/settings/enrich/remove")
    def remove_enrich():
        try:
            edit_config(config_path, lambda doc: doc.pop("enrich", None))
        except ConfigRejected as exc:
            return render(422, "enrich", str(exc))
        except OSError as exc:
            return render(422, "enrich", _not_saved(exc))
        return saved("enrich", "removed")

    @settings.post("/settings/app")
    def save_app():
        given = flask.request.form.get("enrich_batch", "")
        digits = given.strip()
        # A long string of digits is out of range anyway (and int() refuses a very long one).
        batch = int(digits) if _DIGITS.fullmatch(digits) and len(digits) <= 6 else 0
        if not 1 <= batch <= MAX_ENRICH_BATCH:
            return render(422, "app", f"Bitte eine ganze Zahl von 1 bis {MAX_ENRICH_BATCH} "
                                      f"angeben.", enrich_batch=given)

        def change(doc) -> None:
            app = doc.get("app")
            if app is None:
                doc["app"] = {"enrich_batch": batch}
            elif isinstance(app, dict):
                app["enrich_batch"] = batch
            else:
                raise ConfigRejected("[app] must be a table")

        try:
            edit_config(config_path, change)
        except ConfigRejected as exc:
            return render(422, "app", str(exc), enrich_batch=given)
        except OSError as exc:
            return render(422, "app", _not_saved(exc), enrich_batch=given)
        return saved("app")

    @settings.post("/settings/author")
    def save_author():
        given = flask.request.form.get("author", "")
        author = given.strip()
        if not author:
            return render(422, "author", NO_AUTHOR, author=given)

        def change(doc) -> None:
            doc["author"] = author              # the core checks it

        return _edit("author", change, {"author": given}) or saved("author")

    @settings.post("/settings/author/remove")
    def remove_author():
        # The core refuses while a sink has with_author = true; its message names the sink.
        return (_edit("author", lambda doc: doc.pop("author", None), {})
                or saved("author", "removed"))

    @settings.post("/settings/archive")
    def save_archive():
        # The box "Alle Rohdaten behalten" (`keep`, sent only while ticked). Ticked, a missing
        # [archive] is written with ARCHIVE_FOLDER, which is made first (as a source's folder: a
        # folder left by a refused save is empty and harmless); a table already there stays as
        # written, its own path and level too (and anything else under `archive` is the core's to
        # refuse). Not ticked, the table goes; the archive on disk stays, Spine never deletes it.
        keep = "keep" in flask.request.form

        def change(doc) -> None:
            if not keep:
                doc.pop("archive", None)
                return
            if "archive" in doc:
                return
            try:
                (config_path.parent / ARCHIVE_FOLDER).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ConfigRejected(f"Der Ordner {ARCHIVE_FOLDER} lässt sich nicht anlegen: "
                                     f"{exc.strerror or exc}") from None
            doc["archive"] = {"path": ARCHIVE_FOLDER}

        return _edit("archive", change, {}) or saved("archive")

    @settings.app_errorhandler(413)
    def too_large(error):
        # A backup to restore is the card "Sicherung"'s upload; every other is a source's.
        section = "backup" if flask.request.endpoint == "settings.restore" else "sources"
        return render(413, section, f"Die Datei ist zu groß: Die App nimmt höchstens "
                                    f"{upload_limit()} an.")

    @settings.post("/settings/wiki")
    def save_wiki():
        form = flask.request.form
        name = form.get("name", "").strip() or DEFAULT_WIKI
        original = form.get("original_name", "").strip()
        forge = form.get("forge")       # None from a page without the field: the wiki's forge
        forge = forge.strip() if forge is not None else None
        web_url = form.get("web_url", "").strip()
        branch = form.get("branch", "").strip() or DEFAULT_BRANCH
        language = form.get("language", "").strip()
        mode = form.get("mode", "").strip() or DIRECT
        maintain_pages = "maintain_pages" in form
        token = form.get("token", "").strip()           # never logged, never shown again
        routing = _Routing.of(form)
        kept = dict(name=form.get("name", ""), original_name=original, forge=forge or "",
                    web_url="" if "@" in web_url else web_url, branch=form.get("branch", ""),
                    language=form.get("language", ""), mode=mode,
                    maintain_pages="on" if maintain_pages else "", **routing.kept())

        def refused(message: str) -> tuple[str, int]:
            return render(422, "wiki", _secret_not_kept(message, token, "Token"), **kept)

        if not SINK_NAME.fullmatch(name):
            return refused(bad_name(name))
        if forge is not None and forge not in FORGES:
            return refused(UNKNOWN_FORGE)
        token_name = wiki_token_name(name)
        names = area_names(config_path)

        def change(doc) -> None:
            sinks = tables(doc, "sink")
            table = _named_sink(sinks, original, "wiki") if original else None
            if table is not None and "forge" not in table:
                raise ConfigRejected(NO_LOCAL_EDIT)
            _refuse_taken(sinks, name, table)
            _refuse_manual_rename(table, name)
            # The core checks web_url by the forge written; a page without the field keeps the
            # wiki's forge, a new wiki gets NEW_FORGE.
            values = {"provider": "wiki", "forge": forge or NEW_FORGE, "web_url": web_url,
                      "branch": branch}
            if forge is None and table is not None:
                del values["forge"]
            if table is None:
                append_table(doc, "sink", {"name": name, "provider": "wiki",
                                           "repo": f"wikis/{name}"})
                table = tables(doc, "sink")[-1]
            table["name"] = name
            table.update(values)        # repo, the thresholds, … (by hand) stay as they are
            if "repo" not in table:
                table["repo"] = f"wikis/{name}"
            if language:
                table["language"] = language
            else:
                table.pop("language", None)     # like [enrich] language
            if mode == DIRECT:
                table.pop("mode", None)         # the default (R3)
            else:
                table["mode"] = mode            # the core checks it (pr_only needs a token)
            if maintain_pages:
                table.pop("maintain_pages", None)       # the default, like mode
            else:
                table["maintain_pages"] = False
            routing.apply(table, names)
            _name_secret(instance, table, "token", token_name, bool(token))

        response = _edit("wiki", change, kept, typed=token, what="Token")
        if response is not None:
            return response
        if token:
            try:
                write_secret(instance, token_name, token)
            except OSError as exc:
                return refused(f"Das Token lässt sich nicht speichern: {exc.strerror or exc}")
        return saved("wiki", item=name)

    @settings.post("/settings/wiki/<name>/init")
    def init_wiki(name: str):
        wiki = next((w for w in _wikis(read_settings(instance)) if w.name == name), None)
        if wiki is None:
            return render(422, "wiki", STALE_SINKS)
        return _start(WIKI_INIT_TITLE, one_step(("wiki", "init", "--sink", wiki.name)))

    @settings.post("/settings/wiki/<name>/remove")
    def remove_wiki(name: str):
        # Its token file and working copy stay. The core refuses what breaks its rules (a summary
        # bank needs a wiki); the home wiki goes only without [enrich] (with it, the app would set
        # it up again; without, every run would skip it).
        def change(doc) -> None:
            sinks = tables(doc, "sink")
            table = _named_sink(sinks, name, "wiki")
            if table.get("home") is True and "enrich" in doc:
                raise ConfigRejected(NO_HOME_REMOVAL)
            _drop_sink(doc, sinks, table)

        return _edit("wiki", change, {}) or saved("wiki", "removed")

    @settings.post("/settings/hindsight")
    def save_hindsight():
        form = flask.request.form
        name = form.get("name", "").strip()
        original = form.get("original_name", "").strip()
        base_url, bank = form.get("base_url", "").strip(), form.get("bank", "").strip()
        content = form.get("content", "").strip() or "chat"
        api_key = form.get("api_key", "").strip()       # never logged, never shown again
        routing = _Routing.of(form)
        kept = dict(name=form.get("name", ""), original_name=original,
                    base_url="" if "@" in base_url else base_url, bank=bank, content=content,
                    **routing.kept())

        def refused(message: str) -> tuple[str, int]:
            return render(422, "hindsight", _secret_not_kept(message, api_key, "Schlüssel"),
                          **kept)

        if not SINK_NAME.fullmatch(name):
            return refused(bad_name(name))
        key_name = hindsight_key_name(name)
        names = area_names(config_path)

        def change(doc) -> None:
            sinks = tables(doc, "sink")
            table = _named_sink(sinks, original, "hindsight") if original else None
            _refuse_taken(sinks, name, table)
            _refuse_manual_rename(table, name)
            if table is None:
                append_table(doc, "sink", {"name": name, "provider": "hindsight"})
                table = tables(doc, "sink")[-1]
            table["name"] = name
            # The core checks them (content = "summary" needs a wiki, with_author an author).
            table.update({"base_url": base_url, "bank": bank, "content": content})
            routing.apply(table, names)
            _name_secret(instance, table, "api_key", key_name, bool(api_key))

        response = _edit("hindsight", change, kept, typed=api_key, what="Schlüssel")
        if response is not None:
            return response
        if api_key:
            try:
                write_secret(instance, key_name, api_key)
            except OSError as exc:
                return refused(f"Der Schlüssel lässt sich nicht speichern: "
                               f"{exc.strerror or exc}")
        return saved("hindsight", item=name)

    @settings.post("/settings/hindsight/<name>/remove")
    def remove_hindsight(name: str):
        def change(doc) -> None:
            sinks = tables(doc, "sink")
            _drop_sink(doc, sinks, _named_sink(sinks, name, "hindsight"))

        return _edit("hindsight", change, {}) or saved("hindsight", "removed")

    @settings.post("/settings/sinks/<name>/areas/take-in")
    def take_in_areas(name: str):
        # Only this wiki's `tags`: the core refuses what breaks the coverage rule (a home wiki
        # filtered by hand), its message stands at the card.
        sent = tuple(flask.request.form.getlist("areas"))
        wiki = next((w for w in _wikis(read_settings(instance)) if w.name == name), None)
        if wiki is None or not sent or sent != wiki.missing_areas:
            return render(422, "wiki", STALE_SINKS)

        def change(doc) -> None:
            _written_tags(_named_sink(tables(doc, "sink"), name, "wiki"), wiki.tags).extend(sent)

        return _edit("wiki", change, {}) or saved("wiki")

    @settings.post("/settings/sinks/<name>/areas/remove")
    def remove_areas(name: str):
        sent = tuple(flask.request.form.getlist("areas"))
        view = read_settings(instance)
        # A sink gone meantime has no card of its own: the message stands at the wikis'.
        section, sink = next(((section, sink)
                              for section, sinks in (("wiki", _wikis(view)),
                                                     ("hindsight", view.hindsight))
                              for sink in sinks if sink.name == name), ("wiki", None))
        if sink is None or not sent or sent != sink.stale_areas:
            return render(422, section, STALE_SINKS)

        def change(doc) -> None:
            table = _named_sink(tables(doc, "sink"), name, section)    # the card's provider
            tags = _written_tags(table, sink.tags)
            for i in reversed(range(len(tags))):
                if tags[i] in sent:
                    del tags[i]
            if not tags:                    # no filter: the sink takes every area
                del table["tags"]
                table.pop("include_untagged", None)

        return _edit(section, change, {}) or saved(section, "areas_removed")

    def _edit(section: str, change, kept: dict, *, typed: str = "", what: str = ""):
        """edit_config(change): None once saved, else the page with the reason at `section`;
        `typed` is a secret typed into the form, `what` its word (_secret_not_kept)."""
        try:
            edit_config(config_path, change)
        except _Stale:
            message = STALE_SINKS
        except ConfigRejected as exc:
            message = str(exc)
        except OSError as exc:
            message = _not_saved(exc)
        else:
            return None
        return render(422, section, _secret_not_kept(message, typed, what), **kept)

    @settings.post("/settings/backup")
    def backup():
        """The whole SSOT as the download spine-<date>.db: `spine backup` into a new file below
        BACKUP_TMP, sent and removed once the response is closed."""
        job = runner.current()
        if job is not None and job.state == "running":
            return render(422, "backup", JOB_ERRORS["busy"])
        folder = instance.home / BACKUP_TMP
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            return render(422, "backup", f"Die Sicherung lässt sich nicht anlegen: "
                                         f"{exc.strerror or exc}")
        out = folder / f"{uuid.uuid4().hex}.db"
        rc, output = run_spine(config_path, ("backup", str(out)), timeout=BACKUP_TIMEOUT)
        if rc != 0:
            out.unlink(missing_ok=True)
            return render(422, "backup", output.strip() or f"spine backup ended with rc {rc}")
        response = flask.send_file(out, as_attachment=True,
                                   download_name=f"spine-{date.today():%Y-%m-%d}.db")
        # A passed-through response never calls its close functions (Werkzeug hands the server
        # the file wrapper alone), so the copy would stay; streamed, closing the response closes
        # the file first, then removes it (on Windows too).
        response.direct_passthrough = False
        response.call_on_close(lambda: out.unlink(missing_ok=True))
        return response

    @settings.post("/settings/restore")
    def restore():
        """Take the backup sent as `file` into RESTORE_DIR/RESTORE_FILE and show the preview of
        `spine restore`; a refusal of the core stands at the card, the file removed."""
        job = runner.current()
        if job is not None and job.state == "running":
            return render(422, "backup", JOB_ERRORS["busy"])
        upload = flask.request.files.get("file")    # above MAX_CONTENT_LENGTH: too_large
        if upload is None or not upload.filename:
            return render(422, "backup", NO_FILE)
        path = instance.home / RESTORE_DIR / RESTORE_FILE
        try:
            path.parent.mkdir(exist_ok=True)
            with open(path, "wb") as out:       # an earlier upload is replaced
                shutil.copyfileobj(upload.stream, out, 1024 * 1024)
        except OSError as exc:
            path.unlink(missing_ok=True)
            return render(422, "backup", f"Die Datei lässt sich nicht speichern: "
                                         f"{exc.strerror or exc}")
        rc, output = run_spine(config_path, ("restore", str(path)), timeout=RESTORE_TIMEOUT)
        lines = output.strip().splitlines()
        if rc != 2 or not lines or lines[-1] != RESTORE_ASK:
            path.unlink(missing_ok=True)
            return render(422, "backup", output.strip() or f"spine restore ended with rc {rc}")
        return flask.render_template("restore.html", preview=lines[:-1])

    @settings.post("/settings/restore/confirm")
    def confirm_restore():
        """Start `spine restore <upload> --yes` as a job (restore_plan, which removes the upload
        after it). Without an upload the card says so; refused to start, the upload goes too,
        unless the running job is a restore (a second click of the button), which reads it."""
        path = instance.home / RESTORE_DIR / RESTORE_FILE
        if not path.is_file():
            return render(422, "backup", NO_UPLOAD)
        try:
            runner.start(RESTORE_TITLE, restore_plan(path))
        except Busy:
            job = runner.current()
            if job is not None and job.title == RESTORE_TITLE:
                return render(422, "backup", JOB_ERRORS["busy"])
            code = "busy"
        except OSError as exc:              # Runner.start's log file
            log.error("cannot create the run's log file: %s", exc)
            code = "log"
        else:
            return flask.redirect(flask.url_for("settings.page"), code=303)
        path.unlink(missing_ok=True)
        return render(422, "backup", JOB_ERRORS[code])

    @settings.post("/settings/restore/cancel")
    def cancel_restore():
        """"Abbrechen" of the preview: remove the upload (also one a cancelled job left) and go
        back to the card. Refused while a job runs, which may be the restore reading it."""
        job = runner.current()
        if job is not None and job.state == "running":
            return render(422, "backup", JOB_ERRORS["busy"])
        path = instance.home / RESTORE_DIR / RESTORE_FILE
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            return render(422, "backup", f"Die hochgeladene Sicherung lässt sich nicht entfernen: "
                                         f"{exc.strerror or exc}")
        return flask.redirect(flask.url_for("settings.page", open="backup", _anchor="backup"),
                              code=303)

    @settings.post("/settings/check/<part>")
    def check(part: str):
        name = part.removeprefix("sink-")
        if part == "enrich":
            return _start(ENRICH_CHECK_TITLE, check_enrich_plan(config_path))
        if part in CHECKS:
            title, argv = CHECKS[part]
        elif name != part and name and name in _sink_names(read_settings(instance)):
            title, argv = f"Prüfen: {name}", ("check", "--sink", name)
        else:
            flask.abort(404)
        return _start(title, one_step(argv))

    def _start(title: str, plan: Plan) -> flask.Response:
        """Start the job of `plan` titled `title`; back to the page, which shows it."""
        try:
            runner.start(title, plan)
        except Busy:
            code = "busy"
        except OSError as exc:              # Runner.start's log file
            log.error("cannot create the run's log file: %s", exc)
            code = "log"
        else:
            return flask.redirect(flask.url_for("settings.page"), code=303)
        return flask.redirect(flask.url_for("settings.page", error=code), code=303)

    return settings


def _remove_copies(folder: Path) -> None:
    """Remove `folder` (BACKUP_TMP, RESTORE_DIR) with whatever is left in it: an app that ended
    mid-download keeps its copy of the SSOT in BACKUP_TMP, an upload never confirmed (or its job
    cancelled) stays in RESTORE_DIR, and either would hold chats deleted since. Called once as the
    app is made, when no download, upload or job can be in flight; a folder that cannot be removed
    is logged, never a reason not to start."""
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.error("cannot remove the copies of the SSOT in %s: %s", folder, exc)


def _remove_restore_leftovers(config_path: Path) -> None:
    """Remove what a restore job killed in its copy (SIGKILL after the grace of "Abbrechen")
    left beside the SSOT of the spine.toml at `config_path` (remove_restore_leftovers): a copy of
    the backup, chats deleted since included. Called once as the app is made, as _remove_copies;
    a spine.toml that is rejected names no SSOT and is passed over, a file that cannot be removed
    is logged, neither a reason not to start."""
    cfg, _ = load_checked(config_path)
    if cfg is None:
        return
    db = ssot_path(cfg, config_path)
    try:
        remove_restore_leftovers(db)
    except OSError as exc:
        log.error("cannot remove what a restore left beside %s: %s", db, exc)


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


def _confirmations(args) -> dict[str, str]:
    """{section: message} of the confirmation in the query `args`: for known sections only."""
    return {args[key]: text for key, text in DONE.items() if args.get(key) in SECTIONS}


def needs_attention(view: SettingsView) -> frozenset[str]:
    """The cards where the setup still needs something ("Noch etwas fehlt"): the page shows them
    open. All of them while the core rejects spine.toml (its message may be about any section),
    else
    - sources: no source yet, or one whose path is missing or holds no file of its format;
    - areas: no valid area file while [enrich] reads it, or one the core's load_areas refuses;
    - enrich: [app] unusable (its form "Chats je Portion" repairs that), or valid areas but no
      [enrich] yet (the areas are for the language model);
    - wiki: a wiki without its working copy.
    A key or token "nicht gesetzt" alone opens no card: the core takes each as optional (an
    endpoint without a key, Hindsight without auth, pushes with your own git credentials); the
    card's state line says it instead."""
    if view.config_error is not None:
        return frozenset(CARDS)
    cards = set()
    if not view.sources or any(not s.exists or s.files == 0 for s in view.sources):
        cards.add("sources")
    if view.area_count is None and ((view.enrich and not view.areas_elsewhere)
                                    or view.areas_text.strip()):
        cards.add("areas")
    if view.app_error or (view.enrich is None and view.area_count):
        cards.add("enrich")
    if any(not w.repo_exists for w in _wikis(view)):
        cards.add("wiki")
    return frozenset(cards)


def open_cards(view: SettingsView, errors: dict, done: dict, asked: list[str]) -> frozenset[str]:
    """The cards the page shows open: those of needs_attention, the one whose form was refused or
    just saved (`errors`, `done`: {section: message}; [app]'s form is in the card "enrich"), and
    the cards of CARDS among `asked` (the address's `?open=`; anything else opens nothing)."""
    named = {CARD.get(section, section) for section in (*errors, *done)}
    return needs_attention(view) | named | (set(asked) & set(CARDS))


def _not_saved(exc: OSError) -> str:
    return f"Die spine.toml lässt sich nicht speichern: {exc.strerror or exc}"


def suggested_name(name: str) -> str | None:
    """A sink name SINK_NAME takes, built from the refused `name`, or None: lowercased, ä/ö/ü/ß
    as ae/oe/ue/ss, each run of other characters as one "-", without "-" at either end, cut to
    40 characters (and a "-" left at the end dropped)."""
    text = _NOT_IN_NAME.sub("-", name.lower().translate(_UMLAUTS)).strip("-")
    text = text[:40].rstrip("-")
    return text if SINK_NAME.fullmatch(text) else None


def bad_name(name: str) -> str:
    """The message for the sink name `name` that SINK_NAME refuses: the rule, and a valid name
    built from it where there is one."""
    suggestion = suggested_name(name)
    return f"{NAME_RULE} Zum Beispiel: „{suggestion}“." if suggestion else NAME_RULE


def _secret_not_kept(message: str, given: str, what: str) -> str:
    """`message` of a refused form, and when a secret was typed in (`given`, never shown) the
    sentence that it is not saved: the form does not fill it in again, and a save with the field
    left empty keeps the secret as it was (none, on a new sink). `what` is the secret's word on
    the page: "Token" or "Schlüssel". A `message` without a final period (the core's, an
    OSError's) gets one first."""
    if not given:
        return message
    end = "" if message.endswith((".", "!", "?")) else "."
    return f"{message}{end} {_NOT_KEPT[what]}"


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


def _wikis(view: SettingsView) -> tuple:
    """The wikis of `view`: the home wiki first, then the others in the order of spine.toml."""
    return (*([view.wiki] if view.wiki else ()), *view.other_wikis)


def _sink_names(view: SettingsView) -> set[str]:
    """The sinks the page offers "Prüfen" for: the wikis and the Hindsight banks."""
    return {sink.name for sink in (*view.hindsight, *_wikis(view))}


def _named_sink(sinks: list, name: str, provider: str) -> dict:
    """The [[sink]] table `name` of `provider` among `sinks`; _Stale when there is none."""
    table = next((s for s in sinks if s.get("name") == name), None)
    if table is None or table.get("provider") != provider:
        raise _Stale
    return table


def _written_tags(table: dict, shown: tuple[str, ...]) -> list:
    """The `tags` array of the [[sink]] `table`, itself (changing it changes the document); _Stale
    unless it holds `shown`, the filter the page's areas were computed from."""
    tags = table.get("tags")
    if not isinstance(tags, list) or list(tags) != list(shown):
        raise _Stale
    return tags


def _drop_sink(doc, sinks: list, table: dict) -> None:
    """Take the [[sink]] `table` out of `sinks`, the array of tables of `doc`; without a sink left
    the array goes as well (no `sink = []` left behind)."""
    del sinks[next(i for i, s in enumerate(sinks) if s is table)]
    if not sinks:
        del doc["sink"]


def _refuse_taken(sinks: list, name: str, table: dict | None) -> None:
    """ConfigRejected when another [[sink]] than `table` has the name `name`."""
    if any(s.get("name") == name and s is not table for s in sinks):
        raise ConfigRejected(f"Der Name „{name}“ ist schon vergeben: Jeder Eintrag [[sink]] "
                             f"braucht einen eigenen Namen.")


def _refuse_manual_rename(table: dict | None, name: str) -> None:
    """ConfigRejected when `table`, a sink with approval = "manual", would be renamed to `name`:
    its approvals are kept under its name (spine.approvals), so all of its chats would be open
    again."""
    if table is not None and table.get("name") != name and table.get("approval") == "manual":
        raise ConfigRejected(NO_MANUAL_RENAME)


@dataclass(frozen=True)
class _Routing:
    """The fields both sink forms have (wiki and Hindsight): which chats the sink takes and how,
    as sent."""
    approval: str               # "auto" (also when absent) or as sent; the core checks it
    tags: tuple[str, ...]       # the areas ticked, in the form's order, each once
    include_untagged: bool
    with_author: bool
    areas_editable: bool        # the page showed the area boxes unlocked (areas_editable=1)

    @classmethod
    def of(cls, form) -> _Routing:
        tags = (tag.strip() for tag in form.getlist("tags"))
        return cls(approval=form.get("approval", "").strip() or "auto",
                   tags=tuple(dict.fromkeys(tag for tag in tags if tag)),
                   include_untagged="include_untagged" in form,
                   with_author="with_author" in form,
                   areas_editable=form.get("areas_editable") == "1")

    def kept(self) -> dict:
        """The inputs of a refused form, as the page fills them in again."""
        return dict(approval=self.approval, tags=self.tags,
                    include_untagged="on" if self.include_untagged else "",
                    with_author="on" if self.with_author else "")

    def apply(self, table, names: tuple[str, ...] | None) -> None:
        """Set them in the [[sink]] `table`; `names` is the area list (area_names)."""
        table["approval"] = self.approval     # written as it is ("auto" too), like the banks'
        _set_filter(table, self.tags, self.include_untagged, names, self.areas_editable)
        if self.with_author:
            table["with_author"] = True       # the core checks the top-level author
        else:
            table.pop("with_author", None)


def _set_filter(table, tags: tuple[str, ...], include_untagged: bool,
                names: tuple[str, ...] | None, editable: bool) -> None:
    """Set the area filter of the [[sink]] `table` (R4): `tags` as ticked, none ticked = every
    area (no `tags`), `include_untagged` only with a filter (without one the sink takes the chats
    without an area anyway). An area must be in the area list `names`, or (written by hand) in the
    table's `tags` already: the core checks the areas only when it runs. Without a valid area list
    (`names` None) the form's filter is locked: the table's keys stay as they are, and areas or
    include_untagged sent anyway are refused. So it is for a form whose page showed the boxes
    locked (not `editable`: it sends no areas_editable), even when the list is valid by now: its
    save sends no areas, and dropping the filter written by hand would give the sink every chat."""
    if names is None or not editable:
        if tags or include_untagged:
            raise ConfigRejected(NO_AREA_LIST)
        return
    written = table.get("tags")
    known = set(names) | set(written if isinstance(written, list) else ())
    unknown = [tag for tag in tags if tag not in known]
    if unknown:
        raise ConfigRejected(f"Diese Bereiche stehen nicht in der Bereichsliste: "
                             f"{', '.join(unknown)}. Zuerst im Abschnitt „Bereiche“ eintragen.")
    if not tags:
        table.pop("tags", None)
        table.pop("include_untagged", None)
        return
    table["tags"] = list(tags)
    if include_untagged:
        table["include_untagged"] = True
    else:
        table.pop("include_untagged", None)


def _name_secret(instance: Instance, table, key: str, form_file: str, typed: bool) -> None:
    """Point the secret `key` (token, api_key) of the [[sink]] `table` at secrets/`form_file`:
    when one was typed in (it replaces a `<key>_env`), or when none is set and that file was
    placed there by hand. Else the table's secret stays as it is (a renamed sink keeps naming
    the file of its old name)."""
    path = f"secrets/{form_file}"
    if typed:
        table.pop(f"{key}_env", None)
        table[f"{key}_file"] = path
    elif (f"{key}_env" not in table
          and not named_file_is_set(table.get(f"{key}_file"), instance.config_path.parent)
          and non_empty_file(instance.secrets_dir / form_file)):
        table[f"{key}_file"] = path


def _save_upload(stream: IO[bytes], folder: Path, name: str, pattern: str) -> Path:
    """Write `stream` into `folder` as `name` (a secure_filename that matches `pattern`), never
    over a file that is there: else as `<stem>-1<suffix>`, `-2`, … (_NameTaken once such a name no
    longer matches `pattern`). The file lands directly in `folder`, never elsewhere.
    A run may read the folder meanwhile, so the upload is written whole under a hidden name no
    pattern matches (new_hidden_file) and only then given its name, by a hard link, which fails
    on a name that is there (neither a file nor a symlink is replaced); the hidden name goes
    again. A file system without hard links gets os.rename after a check that the name is free:
    a file that lands under that name in between is replaced (a tiny race, accepted there). A
    write that fails leaves nothing behind."""
    folder = folder.resolve()
    stem, suffix = Path(name).stem, Path(name).suffix
    fd, part = new_hidden_file(folder, name, ".part")
    try:
        with os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(stream, out, 1024 * 1024)
        n = 0
        while True:
            candidate = name if n == 0 else f"{stem}-{n}{suffix}"
            if not fnmatchcase(candidate, pattern):
                raise _NameTaken
            target = folder / candidate
            if Path(candidate).name != candidate or target.parent.resolve() != folder:
                raise OSError(f"{candidate} would not land in the source's folder")
            if _put_in_place(part, target):
                return target
            n += 1
    finally:
        part.unlink(missing_ok=True)        # after the link (or gone by the rename), or left


def _put_in_place(part: Path, target: Path) -> bool:
    """Give the written file `part` the name `target`, if that is free: True once done, False
    when `target` is there (as a file, a folder or a link)."""
    try:
        os.link(part, target)
    except FileExistsError:
        return False
    except OSError:                         # no hard links here (FAT, some network shares)
        if os.path.lexists(target):
            return False
        os.rename(part, target)
    return True


def _stored_before(message: str, stored: list[str]) -> str:
    """`message` of an upload of several files that failed at one, and which of the files before
    it are in the folder already (`stored`, the names they got): those stay."""
    if not stored:
        return message
    return f"{message} Schon gespeichert: {', '.join(stored)}."


class _NotAManifest(Exception):
    """The manifest cannot be used; the message says why (NO_MANIFEST, NO_CHAT_FILES)."""


@dataclass(frozen=True)
class _ExportLinks:
    """What a manifest gave for the source `index`: the links of its chat files as (filename,
    export_url), and how many of its chat entries were not shown (`dropped`)."""
    index: int
    links: list[tuple[str, str]]
    dropped: int


def manifest_links(data: bytes) -> tuple[list[tuple[str, str]], int]:
    """(links, dropped) of the manifest of claude.ai's export in `data`: an object whose
    `data_files` is a list of objects with `category`, `filename` and `export_url` (other keys,
    `version` among them, are not looked at). Of the entries of EXPORT_CATEGORY, `links` are those
    with a `filename` the export format's pattern takes and an `export_url` starting with
    EXPORT_LINK, as (filename, export_url) in the manifest's order; `dropped` counts the others.
    Entries of other categories (projects, memories, …) are passed over. _NotAManifest when
    `data` is no JSON object with a `data_files` list (NO_MANIFEST) or the list has no entry of
    EXPORT_CATEGORY (NO_CHAT_FILES)."""
    try:
        manifest = json.loads(data)
    except (ValueError, RecursionError):        # not JSON, not UTF-8, nested too deep
        raise _NotAManifest(NO_MANIFEST) from None
    files = manifest.get("data_files") if isinstance(manifest, dict) else None
    if not isinstance(files, list):
        raise _NotAManifest(NO_MANIFEST)
    chats = [entry for entry in files
             if isinstance(entry, dict) and entry.get("category") == EXPORT_CATEGORY]
    if not chats:
        raise _NotAManifest(NO_CHAT_FILES)
    pattern = NORMALIZERS[EXPORT_FORMAT].files_glob
    links = [(entry["filename"], entry["export_url"]) for entry in chats
             if isinstance(entry.get("filename"), str) and fnmatchcase(entry["filename"], pattern)
             and isinstance(entry.get("export_url"), str)
             and entry["export_url"].startswith(EXPORT_LINK)]
    return links, len(chats) - len(links)
