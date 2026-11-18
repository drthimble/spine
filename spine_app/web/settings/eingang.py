"""The settings' page "Eingang": the sources ([[knowledge]]: add, remove, upload files, read a
manifest) and the raw-file archive ([archive], the card "Rohdaten").

Uploads land in the folder of their source only, one file or several at once (every name is
checked first: one that misses the pattern saves none). A source of claude.ai's official export
(claude-chat-export) also takes the export's manifest: the page then lists its links to the chat
files at the source (manifest_links), the manifest is never stored.

The card "Rohdaten" switches the raw-file archive: its box writes [archive] with ARCHIVE_FOLDER
(and makes the folder) or takes the table out; a table written by hand stays as it is, and the
archive on disk is never touched (save_archive)."""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import IO

import flask
from werkzeug.utils import secure_filename

from spine.errtext import os_reason
from spine.normalizer import NORMALIZERS
from spine_app.config_edit import ConfigRejected, append_table, new_hidden_file, tables
from spine_app.queries.settings import (FORMAT_NAMES, MAIN_FORMATS, OLDER_FORMATS, READ_IN_PLACE,
                                        SourceForm, anchored, instance_folder,
                                        read_settings)
from spine_app.web.filters import format_name
from spine_app.web.settings import (NO_FILE, Refusal, _edit, _Stale, form_values, render, saved,
                                    upload_limit)
from spine_app.web.state import app_state

bp = flask.Blueprint("eingang", __name__)


@bp.get("/settings/eingang")
def page():
    return render(part="eingang")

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
NO_HOME_FOLDER = ("Der Ordner {path} lässt sich nicht finden: das ~ am Anfang lässt sich nicht "
                  "auflösen (kein solcher Benutzer oder kein Benutzerordner).")
STALE = ("Die Quellen in der spine.toml haben sich inzwischen geändert. "
         "Bitte die Seite neu laden und es noch einmal versuchen.")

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

# The folder of the raw-file archive the card "Rohdaten" writes into a new [archive] (relative:
# anchored to the folder of spine.toml, as the core does).
ARCHIVE_FOLDER = "knowledge/archive"

# The console script of claude-chat, a static file of the app (so in the wheel): the row of such
# a source shows it to copy ("Skript zum Kopieren"). Read at each render, from the app's static
# folder; a missing file fails the page, as the wheel would lack it.
CONSOLE_FORMAT = "claude-chat"
CONSOLE_SCRIPT = "claude_chat_export.js"


class _NameTaken(Exception):
    """The upload's name is taken, and no other name would match the source's pattern."""


class _NotAManifest(Exception):
    """The manifest cannot be used; the message says why (NO_MANIFEST, NO_CHAT_FILES)."""


@dataclass(frozen=True)
class ExportLinks:
    """What a manifest gave for the source `index`: the links of its chat files as (filename,
    export_url), and how many of its chat entries were not shown (`dropped`)."""
    index: int
    links: list[tuple[str, str]]
    dropped: int


def page_context(view, refusal: Refusal | None, export: ExportLinks | None) -> dict:
    """What settings.html needs of this part: the formats, the form that adds a source (its
    values, a refused one's inputs: form_values), the paths of a new source, the console script,
    the upload limit, and `export` (None without a manifest just read)."""
    new_source = form_values(refusal, "sources", "source-new", dict(format="", path=""))
    new_source.format = new_source.format or MAIN_FORMATS[0]
    return dict(main_formats=MAIN_FORMATS, older_formats=OLDER_FORMATS,
                new_source=new_source,
                suggested=suggested_paths(), claude_code=claude_code_files(),
                export_format=EXPORT_FORMAT, export_index=export.index if export else None,
                export_links=export.links if export else [],
                export_dropped=export.dropped if export else 0,
                console_format=CONSOLE_FORMAT, console_script=_console_script(),
                upload_limit=upload_limit())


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


def suggested_paths() -> dict[str, str]:
    """The path a new source of each format gets when no other folder is given."""
    return {**{fmt: instance_folder(fmt) for fmt in FORMAT_NAMES if fmt not in READ_IN_PLACE},
            "claude-code": claude_code_files()["projects"]}


def _console_script() -> str:
    """The console script as the app ships it (CONSOLE_SCRIPT in its static folder)."""
    return Path(flask.current_app.static_folder, CONSOLE_SCRIPT).read_text(encoding="utf-8")


@bp.post("/settings/sources/add")
def add_source():
    # A path is given only under "Anderer Ordner…", which is Claude Code's alone: any other
    # format reads its folder of the instance. The same format with the same folder twice (an
    # entry written by hand as well, the path written another way: anchored as the core does)
    # is refused: it would read the same files twice.
    fmt = flask.request.form.get("format", "").strip()
    given = flask.request.form.get("path", "")
    kept = dict(format=fmt, path=given)
    if fmt not in FORMAT_NAMES:
        return render(422, "sources", NO_FORMAT, at="source-new", field="format", **kept)
    if given.strip() and fmt not in READ_IN_PLACE:
        return render(422, "sources", NO_OTHER_FOLDER, at="source-new", field="path", **kept)
    path = given.strip() or suggested_paths()[fmt]       # as given: the core expands a ~
    config_dir = app_state().config_path.parent
    folder = anchored(path, config_dir)
    if folder is None:
        return render(422, "sources", NO_HOME_FOLDER.format(path=path), at="source-new",
                      field="path", **kept)

    def change(doc) -> None:
        if any(entry.get("format") == fmt and isinstance(entry.get("path"), str)
               and anchored(entry["path"], config_dir) == folder
               for entry in tables(doc, "knowledge")):
            raise ConfigRejected(f"{format_name(fmt)} ist schon eingetragen.")
        if path in INSTANCE_FOLDERS:
            # Once the file could be read, before the core's check: a folder left by a refused
            # save is empty and harmless.
            try:
                (config_dir / path).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ConfigRejected(f"Der Ordner {path} lässt sich nicht anlegen: "
                                     f"{os_reason(exc)}") from None
        append_table(doc, "knowledge", {"path": path, "format": fmt})

    return _edit("sources", change, kept, at="source-new") or saved("sources")


@bp.post("/settings/sources/<int:index>/remove")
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

    return (_edit("sources", change, {}, stale=STALE, at=f"source-{index}")
            or saved("sources", "removed"))


@bp.post("/settings/sources/<int:index>/upload")
def upload_source(index: int):
    # One file or several (the parts of an export): every name is checked against the source's
    # pattern before any is saved, so a name that misses saves none of them. Until one is saved
    # a refusal shows the page of the read made here.
    uploads = flask.request.files.getlist("file")   # above MAX_CONTENT_LENGTH: too_large
    view = read_settings(app_state().instance)
    at = f"source-{index}"
    source = _named_source(view.sources, index)
    if source is None:
        return render(422, "sources", STALE, at=at, view=view)
    problem = _upload_problem(source, uploads)
    if problem is not None:
        return render(422, "sources", problem, at=at, view=view)
    names = [secure_filename(upload.filename) for upload in uploads]
    pattern = source.pattern.rsplit("/", 1)[-1]   # the files directly in the folder
    stored: list[str] = []          # the names the files saved so far got
    for upload, name in zip(uploads, names):
        try:
            stored.append(_save_upload(upload.stream, Path(source.resolved), name, pattern).name)
        except _NameTaken:
            return render(422, "sources", _stored_before(
                f"Eine Datei namens {name} liegt schon im Ordner, und diese Quelle liest nur "
                f"Dateien nach dem Muster {source.pattern}.", stored), at=at)
        except OSError as exc:
            return render(422, "sources", _stored_before(
                f"Die Datei lässt sich nicht speichern: {os_reason(exc)}", stored), at=at)
    return saved("sources", "uploaded")


@bp.post("/settings/sources/<int:index>/manifest")
def read_manifest(index: int):
    # Read, never stored: the page lists its links to the chat files at the source.
    upload = flask.request.files.get("manifest")
    view = read_settings(app_state().instance)
    at = f"source-{index}"
    source = _named_source(view.sources, index)
    if source is None:
        return render(422, "sources", STALE, at=at, view=view)
    if source.format != EXPORT_FORMAT:
        return render(422, "sources", NOT_AN_EXPORT, at=at, view=view)
    if upload is None or not upload.filename:
        return render(422, "sources", NO_FILE, at=at, view=view)
    data = upload.stream.read(MANIFEST_LIMIT + 1)
    if len(data) > MANIFEST_LIMIT:
        return render(422, "sources", MANIFEST_TOO_LARGE, at=at, view=view)
    try:
        links, dropped = manifest_links(data)
    except _NotAManifest as exc:
        return render(422, "sources", str(exc), at=at, view=view)
    return render(part="eingang", view=view, export=ExportLinks(index, links, dropped))


@bp.post("/settings/archive")
def save_archive():
    # The box "Alle Rohdaten behalten" (`keep`, sent only while ticked). Ticked, a missing
    # [archive] is written with ARCHIVE_FOLDER, which is made first (as a source's folder: a
    # folder left by a refused save is empty and harmless); a table already there stays as
    # written, its own path and level too (and anything else under `archive` is the core's to
    # refuse). Not ticked, the table goes; the archive on disk stays, Spine never deletes it.
    keep = "keep" in flask.request.form
    config_dir = app_state().config_path.parent

    def change(doc) -> None:
        if not keep:
            doc.pop("archive", None)
            return
        if "archive" in doc:
            return
        try:
            (config_dir / ARCHIVE_FOLDER).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigRejected(f"Der Ordner {ARCHIVE_FOLDER} lässt sich nicht anlegen: "
                                 f"{os_reason(exc)}") from None
        doc["archive"] = {"path": ARCHIVE_FOLDER}

    return _edit("archive", change, {}) or saved("archive")


def _named_source(sources: tuple[SourceForm, ...], index: int) -> SourceForm | None:
    """The source `index` of `sources` when the form's `path` is still its path, else None (the
    page showed another one)."""
    source = next((s for s in sources if s.index == index), None)
    if source is None or source.path != flask.request.form.get("path"):
        return None
    return source


def _upload_problem(source: SourceForm, uploads: list) -> str | None:
    """Why `uploads` cannot go into the folder of `source`, or None: a source read in place, one
    without a folder, no file chosen, or a name that misses the source's pattern."""
    if source.format in READ_IN_PLACE:
        return ("Diese Quelle wird dort gelesen, wo ihr Programm sie ablegt; die App kopiert "
                "keine Dateien hinein.")
    if not source.upload_dir or not source.pattern:
        return "Diese Quelle hat keinen Ordner, in den eine Datei kommen könnte."
    if not uploads or any(not upload.filename for upload in uploads):
        return NO_FILE
    pattern = source.pattern.rsplit("/", 1)[-1]
    if not all(fnmatchcase(secure_filename(upload.filename), pattern) for upload in uploads):
        return (f"Die Datei passt nicht zu dieser Quelle: Ihr Name muss dem Muster "
                f"{source.pattern} folgen.")
    return None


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
