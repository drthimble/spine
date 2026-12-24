"""The settings' page Sources (blueprint "sources"): the sources ([[sources]]: add with a name,
remove, upload files, read a manifest, set the URL and API key of one that fetches its exports)
and the raw-file archive ([archive], the Archive raw data card).

A source's name ([[sources]] `name`, the format's while it has none) is unique over all sources:
a new source gets its folder of the instance (instance_folder) by it, and a source that fetches
its exports (a format whose normalizer has `fetch`, today OpenWebUI) its key file
(source_key_name). The name whose folder is ARCHIVE_FOLDER is the archive's, never a source's.
The key is written by write_secret, never into spine.toml, never shown again: a refusal says only
that it was not saved. A new source that takes a key file already there under its name (left by
a removed source, say) is told so on saving (settings.DONE's `key_kept`, kept_key_file), so that
key is never sent to a new host unnoticed.

Uploads land in the folder of their source only, one file or several at once (every name is
checked first: one that misses the pattern saves none). A source of claude.ai's official export
(claude-chat-export) also takes the export's manifest: the page then lists its links to the chat
files at the source (manifest_links), the manifest is never stored.

The Archive raw data card switches the raw-file archive: its box writes [archive] with
ARCHIVE_FOLDER (and makes the folder) and the junk names ARCHIVE_IGNORE, or takes the table out;
a table written by hand stays as it is but for its `ignore` list, which the card's field edits,
and the archive on disk is never touched (save_archive).

A refusal's text is made in the request's language; the constants below are its keys."""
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

from spine.config import SOURCE_NAME
from spine.errtext import os_reason
from spine.normalizer import NORMALIZERS
from spine.normalizer.openwebui_api import FETCH_FILE
from spine_app.app_table import read_app_settings
from spine_app.config_edit import (ConfigRejected, append_table, multiline_array,
                                   new_hidden_file, write_secret)
from spine_app.queries.settings import (FORMAT_NAMES, MAIN_FORMATS, OLDER_FORMATS, READ_IN_PLACE,
                                        SourceForm, anchored, instance_folder, masked_url,
                                        non_empty_file, offered_formats, read_settings,
                                        source_key_name)
from spine_app.queries.sources import console_since
from spine_app.i18n import text_key
from spine_app.web.filters import format_name
from spine_app.web.language import t
from spine_app.web.settings import (NO_FILE, Refusal, _edit, _secret_not_kept, _Stale,
                                    form_values, name_secret, render, saved, upload_limit)
from spine_app.web.state import app_state

bp = flask.Blueprint("sources", __name__)


@bp.get("/settings/sources")
def page():
    return render(part="sources")

# The path of a new source: every format but READ_IN_PLACE reads the folder of the instance of
# its name (instance_folder, created on saving) and gets its files by upload (or its fetch) only,
# so the form takes no path for it; Claude Code is read where it keeps its transcripts, below its
# config folder: CLAUDE_CONFIG_DIR where set and not empty, else ~/.claude, or in the folder
# "Other folder…" names.
CLAUDE_CONFIG_ENV = "CLAUDE_CONFIG_DIR"
NO_FORMAT = text_key("settings.sources.errors.no_format")
NO_OTHER_FOLDER = text_key("settings.sources.errors.no_other_folder")
NO_HOME_FOLDER = text_key("settings.sources.errors.no_home_folder")      # with {path}
STALE = text_key("settings.sources.errors.stale")
BAD_NAME = text_key("settings.sources.errors.bad_name")                  # with {name}
NAME_TAKEN = text_key("settings.sources.errors.taken")                   # with {name}
ARCHIVE_NAME = text_key("settings.sources.errors.archive_name")         # with {name}, {path}
# The URL and API key of a source that fetches its exports (FETCH_FORMATS): a URL needs a key
# set, a key typed in needs a URL, and another format takes neither (with {formats}).
NO_FETCH = text_key("settings.sources.errors.no_fetch")
NEEDS_KEY = text_key("settings.sources.errors.needs_key")
KEY_NEEDS_URL = text_key("settings.sources.errors.key_needs_url")
# The formats whose normalizer fetches its exports, and the [[sources]] keys of that fetch (as
# spine.config takes them), which go together once the URL is emptied.
FETCH_FORMATS = tuple(fmt for fmt in FORMAT_NAMES if hasattr(NORMALIZERS[fmt], "fetch"))
FETCH_KEYS = ("url", "api_key_env", "api_key_file", "timeout")

# The official claude.ai export: its manifest (member-manifest-*.json, sent by e-mail) names a
# download link per file. "Upload manifest" reads it (never stores it) and lists the links of
# the chat files, the entries of EXPORT_CATEGORY; only links to EXPORT_LINK are shown, as the
# file is the user's upload and its links open in the browser.
EXPORT_FORMAT = "claude-chat-export"
EXPORT_CATEGORY = "conversations"
EXPORT_LINK = "https://claude.ai/export/"
MANIFEST_LIMIT = 64 * 1024      # the real manifest has a few hundred bytes per file
NO_MANIFEST = text_key("settings.sources.errors.no_manifest")
NO_CHAT_FILES = text_key("settings.sources.errors.no_chat_files")
MANIFEST_TOO_LARGE = text_key("settings.sources.errors.manifest_too_large")
NOT_AN_EXPORT = text_key("settings.sources.errors.not_an_export")

# The folder of the raw-file archive the Archive raw data card writes into a new [archive]
# (relative: anchored to the folder of spine.toml, as the core does).
ARCHIVE_FOLDER = "knowledge/archive"
# The names a new [archive] ignores (`ignore`), as spine.toml.example has them: the junk macOS,
# Windows and Linux leave in folders (Finder's .DS_Store, Explorer's Thumbs.db, a trash, an
# editor's backup~). The core has no list of its own: what is ignored stands in spine.toml.
ARCHIVE_IGNORE = (".DS_Store", "._*", ".AppleDouble", ".Spotlight-V100", ".Trashes",
                  ".fseventsd", ".TemporaryItems", ".DocumentRevisions-V100", "__MACOSX",
                  "Thumbs.db", "ehthumbs.db", "desktop.ini", "$RECYCLE.BIN",
                  ".directory", ".Trash-*", "*~", ".nfs*")

# The console script of claude-chat, a static file of the app (so in the wheel): the row of such
# a source shows it to copy ("Script to copy"). Read at each render, from the app's static
# folder; a missing file fails the page, as the wheel would lack it.
CONSOLE_FORMAT = "claude-chat"
CONSOLE_SCRIPT = "claude_chat_export.js"
# Its lines that a render fills in (_console_scripts).
CONSOLE_SINCE = "\n  const SINCE = null;\n"
CONSOLE_SOURCE = '\n  const SOURCE = "";\n'


class _NameTaken(Exception):
    """The upload's name is taken, and no other name would match the source's pattern."""


class _NotAManifest(Exception):
    """The manifest cannot be used; its argument is the key of why (NO_MANIFEST, NO_CHAT_FILES)."""


@dataclass(frozen=True)
class ExportLinks:
    """What a manifest gave for the source `index`: the links of its chat files as (filename,
    export_url), and how many of its chat entries were not shown (`dropped`)."""
    index: int
    links: list[tuple[str, str]]
    dropped: int


def page_context(view, refusal: Refusal | None, export: ExportLinks | None) -> dict:
    """What settings.html needs of this part: the formats, the form that adds a source (its
    values, a refused one's inputs: form_values), the URL forms of the sources that fetch their
    exports (by index, as new_source), the archive card's form (its names never archived),
    Claude Code's folders, the console script of each such source, the upload limit, and `export`
    (None without a manifest just read). The form offers a hidden format (FORMAT_UNLOCKS) only once [app] unlock
    names its option; its help then says how to use it too."""
    new_source = form_values(refusal, "sources", "source-new",
                             dict(format="", path="", name="", url=""))
    new_source.format = new_source.format or MAIN_FORMATS[0]
    new_source.open = not view.sources or new_source.refusal is not None
    fetch_forms = {source.index: form_values(refusal, "sources", f"source-{source.index}",
                                             dict(url=source.url))
                   for source in view.sources if source.format in FETCH_FORMATS}
    archive_form = form_values(refusal, "archive", "archive",
                               dict(ignore="\n".join(view.archive_ignore)))
    unlock = read_app_settings(app_state().config_path).unlock
    main_formats = offered_formats(MAIN_FORMATS, unlock, new_source.format)
    older_formats = offered_formats(OLDER_FORMATS, unlock, new_source.format)
    return dict(main_formats=main_formats, older_formats=older_formats,
                new_source=new_source, fetch_forms=fetch_forms, archive_form=archive_form,
                claude_code=claude_code_files(),
                export_format=EXPORT_FORMAT, export_index=export.index if export else None,
                export_links=export.links if export else [],
                export_dropped=export.dropped if export else 0,
                console_format=CONSOLE_FORMAT, console_scripts=_console_scripts(view.sources),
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


def _console_scripts(sources) -> dict[int, str]:
    """The console script of each claude-chat source, by its index: as the app ships it
    (CONSOLE_SCRIPT in its static folder), with the time of the newest message that source has
    brought (console_since) as its SINCE, null (all chats) without one, and the source's name as
    its SOURCE (left empty for a name the core refuses)."""
    shown = [source for source in sources if source.format == CONSOLE_FORMAT]
    if not shown:
        return {}
    script = Path(flask.current_app.static_folder, CONSOLE_SCRIPT).read_text(encoding="utf-8")
    config_path = app_state().config_path
    scripts = {}
    for source in shown:
        text = script
        if SOURCE_NAME.fullmatch(source.name):
            text = text.replace(CONSOLE_SOURCE, f'\n  const SOURCE = "{source.name}";\n')
        since = console_since(config_path, source.name)
        if since is not None:
            text = text.replace(CONSOLE_SINCE, f'\n  const SINCE = "{since}";\n')
        scripts[source.index] = text
    return scripts


@bp.post("/settings/sources/add")
def add_source():
    # A path is given only under "Other folder…", which is Claude Code's alone: any other
    # format reads the folder of the instance of its name. A blank name is the format's (the
    # name of an entry without one); a name another source has (an entry written by hand too,
    # by its format) is refused here, and the core refuses it too (config.source_name_taken),
    # should one come in meanwhile. The URL and key go with a format that fetches its exports
    # only (their fields are hidden by CSS for any other, but still send what they hold).
    form = flask.request.form
    fmt = form.get("format", "").strip()
    given = form.get("path", "")
    name = form.get("name", "").strip() or fmt
    url = form.get("url", "").strip()
    api_key = form.get("api_key", "").strip()       # never logged, never shown again
    # The inputs for a refusal: never the key, nor a URL that may hold a password.
    kept = dict(format=fmt, path=given, name=form.get("name", ""),
                url=masked_url(url))

    def refused(message: str, field: str = "") -> tuple[str, int]:
        return render(422, "sources", _secret_not_kept(message, api_key, "key"),
                      at="source-new", field=field, **kept)

    if fmt not in FORMAT_NAMES:
        return refused(t(NO_FORMAT), "format")
    if given.strip() and fmt not in READ_IN_PLACE:
        return refused(t(NO_OTHER_FOLDER), "path")
    if not SOURCE_NAME.fullmatch(name):
        return refused(t(BAD_NAME, name=name), "name")
    instance = app_state().instance
    if instance_folder(name) == ARCHIVE_FOLDER:
        return refused(t(ARCHIVE_NAME, name=name, path=ARCHIVE_FOLDER), "name")
    if any(source.name == name for source in read_settings(instance).sources):
        return refused(t(NAME_TAKEN, name=name), "name")
    key_there = non_empty_file(instance.secrets_dir / source_key_name(name))
    problem = _fetch_problem(fmt, url, api_key, key_there)
    if problem is not None:
        return refused(*problem)
    path = given.strip() or (claude_code_files()["projects"] if fmt in READ_IN_PLACE
                             else instance_folder(name))     # as given: the core expands a ~
    config_dir = instance.config_path.parent
    if anchored(path, config_dir) is None:
        return refused(t(NO_HOME_FOLDER, path=path), "path")
    entry = {"path": path, "format": fmt, "name": name}
    if url:
        entry.update(url=url, api_key_file=f"secrets/{source_key_name(name)}")
    index = -1                                  # of the new entry, once appended

    def change(doc) -> None:
        nonlocal index
        append_table(doc, "sources", entry)     # refuses a `sources` of another type first
        index = len(doc["sources"]) - 1
        if fmt not in READ_IN_PLACE:
            # Once the file could be read, before the core's check: a folder left by a refused
            # save is empty and harmless.
            try:
                (config_dir / path).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ConfigRejected(t("settings.sources.errors.no_folder", path=path,
                                       reason=os_reason(exc))) from None

    response = _edit("sources", change, kept, typed=api_key, what="key", at="source-new")
    if response is not None:
        return response
    # spine.toml has the source now: a key that cannot be written is said at its row, whose
    # form takes the key.
    not_written = _write_key(instance, name, api_key, lambda message: render(
        422, "sources", _secret_not_kept(message, api_key, "key"), at=f"source-{index}"))
    if not_written is not None:
        return not_written
    if url and not api_key and key_there:
        return saved("sources", "key_kept", item=name)
    return saved("sources")


def kept_key_file(view, name: str) -> str | None:
    """The key file (`secrets/<source_key_name>`) settings.DONE's `key_kept` names for the
    source `name` of `view` (the address's `?item=`), or None when no source of a format that
    fetches has that name: no text of the address goes into the page."""
    if not any(source.name == name and source.format in FETCH_FORMATS for source in view.sources):
        return None
    return f"secrets/{source_key_name(name)}"


@bp.post("/settings/sources/<int:index>/fetch")
def save_fetch(index: int):
    # The URL and key of a source that fetches its exports. An empty key keeps the one set; an
    # empty URL makes it an upload-only source: its fetch keys go (the key file stays, as a
    # sink's removal leaves its secret). Until spine.toml is written a refusal shows the page of
    # the read made here.
    form = flask.request.form
    url = form.get("url", "").strip()
    api_key = form.get("api_key", "").strip()       # never logged, never shown again
    kept = dict(url=masked_url(url))
    instance = app_state().instance
    view = read_settings(instance)
    at = f"source-{index}"

    def refused(message: str, field: str = "", read=view) -> tuple[str, int]:
        return render(422, "sources", _secret_not_kept(message, api_key, "key"), at=at,
                      field=field, view=read, **kept)

    source = _named_source(view.sources, index)
    if source is None:
        return refused(t(STALE))
    problem = _fetch_problem(source.format, url, api_key, source.key_set)
    if problem is not None:
        return refused(*problem)
    key_name = source_key_name(source.name)

    def change(doc) -> None:
        entries = doc.get("sources")
        if (not isinstance(entries, list) or not 0 <= index < len(entries)
                or not isinstance(entries[index], dict)
                or entries[index].get("path") != source.path):
            raise _Stale
        entry = entries[index]
        if not url:
            for key in FETCH_KEYS:
                entry.pop(key, None)
            return
        entry["url"] = url
        # A key typed in replaces one from the environment; else the key stays as it is, but
        # the form's file placed by hand is named while no other key is set (as a sink's).
        name_secret(entry, "api_key", key_name, bool(api_key), instance)

    response = _edit("sources", change, kept, typed=api_key, what="key", stale=STALE, at=at)
    if response is not None:
        return response
    return (_write_key(instance, source.name, api_key,
                       lambda message: refused(message, read=None)) or saved("sources"))


def _fetch_problem(fmt: str, url: str, api_key: str, key_set: bool) -> tuple[str, str] | None:
    """Why the source of format `fmt` cannot take `url` and the key typed in (`api_key`), with the
    field it is about, or None: a format that does not fetch takes neither, a key needs a URL,
    and a URL a key, typed in or already set (`key_set`)."""
    if (url or api_key) and fmt not in FETCH_FORMATS:
        return (t(NO_FETCH, formats=", ".join(map(format_name, FETCH_FORMATS))),
                "url" if url else "api_key")
    if api_key and not url:
        return t(KEY_NEEDS_URL), "url"
    if url and not api_key and not key_set:
        return t(NEEDS_KEY), "api_key"
    return None


def _write_key(instance, name: str, api_key: str, refused):
    """Write the key typed in (`api_key`, none: nothing to do) into the key file of the source
    `name` (source_key_name), once spine.toml names it: None once written, else `refused` with
    why it could not be (spine.toml stays saved, the form says the key is not)."""
    if not api_key:
        return None
    try:
        write_secret(instance, source_key_name(name), api_key)
    except OSError as exc:
        return refused(t("settings.secret.key_not_saved", reason=os_reason(exc)))
    return None


@bp.post("/settings/sources/<int:index>/remove")
def remove_source(index: int):
    expected = flask.request.form.get("path", "")

    def change(doc) -> None:
        entries = doc.get("sources")
        if (not isinstance(entries, list) or not 0 <= index < len(entries)
                or not isinstance(entries[index], dict)
                or entries[index].get("path") != expected):
            raise _Stale
        if len(entries) == 1:
            del doc["sources"]        # no `sources = []` left behind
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
        return render(422, "sources", t(STALE), at=at, view=view)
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
                t("settings.sources.errors.name_taken", name=name, pattern=source.pattern),
                stored), at=at)
        except OSError as exc:
            return render(422, "sources", _stored_before(
                t("settings.file_not_saved", reason=os_reason(exc)), stored), at=at)
    return saved("sources", "uploaded")


@bp.post("/settings/sources/<int:index>/manifest")
def read_manifest(index: int):
    # Read, never stored: the page lists its links to the chat files at the source.
    upload = flask.request.files.get("manifest")
    view = read_settings(app_state().instance)
    at = f"source-{index}"
    source = _named_source(view.sources, index)
    if source is None:
        return render(422, "sources", t(STALE), at=at, view=view)
    if source.format != EXPORT_FORMAT:
        return render(422, "sources", t(NOT_AN_EXPORT), at=at, view=view)
    if upload is None or not upload.filename:
        return render(422, "sources", t(NO_FILE), at=at, view=view)
    data = upload.stream.read(MANIFEST_LIMIT + 1)
    if len(data) > MANIFEST_LIMIT:
        return render(422, "sources", t(MANIFEST_TOO_LARGE), at=at, view=view)
    try:
        links, dropped = manifest_links(data)
    except _NotAManifest as exc:
        return render(422, "sources", t(exc.args[0]), at=at, view=view)
    return render(part="sources", view=view, export=ExportLinks(index, links, dropped))


@bp.post("/settings/archive")
def save_archive():
    # The box "Archive every imported file" (`keep`, sent only while ticked) and the field of the
    # names never archived (`ignore`, one per line; shown only while the archive is on). Ticked,
    # a missing [archive] is written with ARCHIVE_FOLDER, which is made first (as a source's
    # folder: a folder left by a refused save is empty and harmless), and ARCHIVE_IGNORE; a table
    # already there keeps its path and level (and anything else under `archive` is the core's to
    # refuse), and with the field its `ignore` becomes the field's names (blank lines and spaces
    # around a name dropped; none: the key goes). Not ticked, the table goes; the archive on
    # disk stays, Spine never deletes it.
    form = flask.request.form
    keep = "keep" in form
    given = form.get("ignore")
    config_dir = app_state().config_path.parent

    def change(doc) -> None:
        if not keep:
            doc.pop("archive", None)
            return
        if "archive" in doc:
            table = doc["archive"]
            if given is not None and isinstance(table, dict):
                names = [line.strip() for line in given.splitlines() if line.strip()]
                if names:
                    table["ignore"] = multiline_array(names)
                else:
                    table.pop("ignore", None)
            return
        try:
            (config_dir / ARCHIVE_FOLDER).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigRejected(t("settings.sources.errors.no_folder", path=ARCHIVE_FOLDER,
                                   reason=os_reason(exc))) from None
        doc["archive"] = {"path": ARCHIVE_FOLDER, "ignore": multiline_array(ARCHIVE_IGNORE)}

    kept = {} if given is None else {"ignore": given}
    return (_edit("archive", change, kept, field="ignore" if given is not None else "")
            or saved("archive"))


def _named_source(sources: tuple[SourceForm, ...], index: int) -> SourceForm | None:
    """The source `index` of `sources` when the form's `path` is still its path, else None (the
    page showed another one)."""
    source = next((s for s in sources if s.index == index), None)
    if source is None or source.path != flask.request.form.get("path"):
        return None
    return source


def _upload_problem(source: SourceForm, uploads: list) -> str | None:
    """Why `uploads` cannot go into the folder of `source`, or None: a source read in place, one
    without a folder, no file chosen, a name that misses the source's pattern, or, at a source
    of a format that fetches, the name of the fetched file (FETCH_FILE: a fetch replaces it)."""
    if source.format in READ_IN_PLACE:
        return t("settings.sources.errors.read_in_place")
    if not source.upload_dir or not source.pattern:
        return t("settings.sources.errors.no_upload_folder")
    if not uploads or any(not upload.filename for upload in uploads):
        return t(NO_FILE)
    pattern = source.pattern.rsplit("/", 1)[-1]
    names = [secure_filename(upload.filename) for upload in uploads]
    if not all(fnmatchcase(name, pattern) for name in names):
        return t("settings.sources.errors.pattern", pattern=source.pattern)
    if source.format in FETCH_FORMATS and FETCH_FILE in names:
        return t("settings.sources.errors.fetch_file", name=FETCH_FILE)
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
    return f"{message} {t('settings.sources.errors.stored_before', names=', '.join(stored))}"


def manifest_links(data: bytes) -> tuple[list[tuple[str, str]], int]:
    """(links, dropped) of the manifest of claude.ai's export in `data`: an object whose
    `data_files` is a list of objects with `category`, `filename` and `export_url` (other keys,
    `version` among them, are not looked at). Of the entries of EXPORT_CATEGORY, `links` are those
    with a `filename` the export format's pattern takes and an `export_url` starting with
    EXPORT_LINK, as (filename, export_url) in the manifest's order; `dropped` counts the others.
    Entries of other categories (projects, memories, …) are passed over. _NotAManifest when
    `data` is no JSON object with a `data_files` list (NO_MANIFEST) or the list has no entry of
    EXPORT_CATEGORY (NO_CHAT_FILES), with the key of why."""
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
