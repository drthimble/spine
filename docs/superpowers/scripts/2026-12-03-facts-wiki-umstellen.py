"""One-off: move the facts wiki (a clone of it) to the page model (spec 2026-12-03 §9). Not part
of the package, no CLI command; run once, then keep for the record.

    uv run python docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py CLONE --name NAME
    uv run python docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py CLONE --name NAME --commit

Without --commit: a unified diff of every change and notes, nothing written. With --commit: the
changes written, moved files removed, one commit, no push (the human looks and pushes). A clone
with uncommitted changes (untracked files too) is refused. A second run on the moved wiki changes
nothing.

Every path the old wiki-schema.toml's `ignore` globs match (as Thalamus matched them:
PurePosixPath.full_match; the Hermes skill files in skill/**) is left as it is, and so is every
other `_*.md` that is no template of a type the old schema knows (both listed in one line each);
only the old `**/_*.md` does not keep a template of a known type in place. The old globs the new
schema lacks, but for those about `_` files, go into the new `ignore`.

Per other tracked `*.md` file, but README.md, INDEX.md and SCHEMA.md at the top (below) and paths
with a segment that starts with `_` (as Spine's wiki reads pages, spine/wiki/sources.py: a
README.md in a folder is a page like any other):
- a page that has `author` stays as it is (listed);
- else `author: "<name>"` becomes its first front matter line, `tags: ["<first folder>"]` its
  second when the page lies in a folder and its front matter has no top-level `tags` key (plain
  or quoted; the folder name normalised like a label, spine.wiki.topics.normalize_label; a name
  that gives no valid topic segment adds no tags, listed), `type: X` becomes `template: X` (the
  rest of the line as written), and `stale_after` is added when the page's `type` (its front
  matter's, read as YAML reads a plain or quoted scalar) has an own `max_age_days` in the old
  wiki-schema.toml and the page has no `stale_after` yet (>= 3650: "never", else the number);
  pages without or with an unknown `type` are listed, so are pages that keep their own `tags`
  (apart: those whose own tags give no topic as Spine reads them: empty, no list, no valid tag);
- a page that would get tags but has a `tags:` line below another key is left as it is
  (listed; Spine would read that line as its tags);
- a page without front matter gets one with these lines only.
With `pages = true` Spine's wiki sink writes README.md, INDEX.md and SCHEMA.md at the top on its
first run, over whatever is there. So the hand-written ones move: README.md (the old start
page) to `startseite-vorher.md`, SCHEMA.md to `schema-vorher.md`, INDEX.md to `index-vorher.md`,
each changed as a page at the top (no tags; one with `author` moves as it is); a target that is
there already (any case) is refused. Page bodies stay: the links to these files at the top are
listed (they will point to Spine's files).
Templates: `_template.md` -> `_templates/<the type with paths = ["**"]>.md`,
`**/_<type>_template.md` -> `_templates/<type>.md`, their `type` line dropped and `stale_after`
added as for their pages. Required stays what the old type required (Thalamus' wiki check takes
every `##` heading of a template as a required section and every `- **Key**:` line as a required
key): in a moved template a `## X` that is none of the type's `sections` becomes `### X`, a
`- **K**:` whose K is none of its `keys` becomes `- K:`; every other byte stays. Every type with
`sections`/`keys` and no template file gets a generated `_templates/<type>.md` (`## <section>`,
`- **<key>**: `). `_meta/wiki.toml` (when missing; `pages = true`: Spine then maintains
INDEX.md, README.md and a list of links per tag over the human pages of this wiki) and the new
`wiki-schema.toml` (Spine's template, the old file's anchor rule and other `ignore` globs kept)
are written. Target paths are refused when two differ only in case, when one differs only in
case from a tracked file, when an untracked (ignored) file or folder is in the way, and when a
type name is no plain name.

Besides those template lines only front matter lines change; every other byte of a file stays
(facts are sacred): each new text is checked against the old one before anything is shown or
written (the old head's lines kept in order, only `author`, `tags` and `stale_after` added).
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from spine.enrich.schema import TOPIC_PATH
from spine.enrich.tags import TAG_SLUG
from spine.facts.edits import front_matter_length
from spine.wiki.chatfile import (FrontMatterError, front_matter_end, front_matter_line,
                                 parse_page_front_matter)
from spine.wiki.forges import FORGES
from spine.wiki.git import WikiRepoError
from spine.wiki.pagefile import hrefs, link_target, render_wiki_schema
from spine.wiki.repo import LinkedFileError, check_repo, refuse_linked
from spine.wiki.settings import SETTINGS_FILE, WikiSettings, WikiSettingsError, dump_settings
from spine.wiki.topics import normalize_label

COMMIT_MESSAGE = "facts wiki: page model (author, tags, templates, old README/SCHEMA kept, _meta/wiki.toml)"
SCHEMA_FILE = "wiki-schema.toml"
TEMPLATES = "_templates"
_SKIP_NAMES = ("README.md", "INDEX.md", "SCHEMA.md")     # at the top only
# Spine's files at the top (written by the wiki sink when pages = true) -> where the old,
# hand-written ones go.
_TOP_MOVES = {"README.md": "startseite-vorher.md", "SCHEMA.md": "schema-vorher.md",
              "INDEX.md": "index-vorher.md"}
_ROOT_TEMPLATE = "_template.md"
_AFTER = ("then: after the push, run the facts wiki's wiki sink once, so README.md, INDEX.md and "
          "SCHEMA.md exist")
# A type name that may become a file name in _templates/.
_TYPE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_TYPE_TEMPLATE = re.compile(rf"_(?P<type>{_TYPE_NAME.pattern})_template\.md")
_NEVER_FROM = 3650           # max_age_days from here on: the page does not go stale
# A front matter line of a top-level key (no indent): the key, plain or in quotes, then the colon.
_KEY = re.compile(r"(?P<q>[\"']?)(?P<key>[A-Za-z_][A-Za-z0-9_-]*)(?P=q)[ \t]*:")
# A `tags` key below another key (indented, maybe a list item): Spine reads no tags from it.
_NESTED_TAGS = re.compile(r"[ \t]+(?:-[ \t]+)?([\"']?)tags\1[ \t]*:")
# Markdown as Thalamus' wiki check reads it (thalamus/sources/wiki/page.py): a heading, a line
# that opens or closes a code block, a fact "- **Key**: Value" (or "* ", or a task item).
_HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"\s{0,3}(```|~~~)")
_FACT = re.compile(r"\s*[-*]\s+(?:\[[ xX]\]\s+)?\*\*(.+?)\*\*\s*:?\s*(.*)$")
_HEADING_MAX = 300           # Thalamus reads no heading in a longer line


class MoveError(Exception):
    """The clone cannot be moved as it is; the message says why (fix it by hand first)."""


@dataclass
class Plan:
    texts: dict[str, str] = field(default_factory=dict)      # path -> new text (changed or new)
    old: dict[str, str] = field(default_factory=dict)        # path -> old text, for the diff
    moves: dict[str, str] = field(default_factory=dict)      # old path -> new path
    notes: list[str] = field(default_factory=list)


# --- git ------------------------------------------------------------------------------------

def _git(repo: Path, *args: str, stdin: bytes | None = None,
         ok: tuple[int, ...] = (0,)) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True,
                          check=False)
    if done.returncode not in ok:
        raise MoveError(f"git {' '.join(args)} failed: "
                        f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode("utf-8")


def _check_clean(repo: Path) -> None:
    if _git(repo, "status", "--porcelain", "--untracked-files=all").strip():
        raise MoveError(f"{repo} has uncommitted changes (or untracked files); commit or remove "
                        f"them first, or use a fresh clone")


def _tracked(repo: Path) -> list[str]:
    return sorted(p for p in _git(repo, "ls-files", "-z").split("\0") if p)


def _ignored(repo: Path, paths: list[str]) -> list[str]:
    """Those of `paths` that git ignores (it would not add them)."""
    if not paths:
        return []
    out = _git(repo, "check-ignore", "--stdin", "-z", stdin="\0".join(paths).encode("utf-8"),
               ok=(0, 1))
    return sorted(p for p in out.split("\0") if p)


# --- reading --------------------------------------------------------------------------------

def _read(repo: Path, rel: str) -> str:
    """The text of `rel`, bytes decoded as UTF-8 (CRLF stays); never through a link."""
    path = repo / rel
    try:
        refuse_linked(repo, path)
    except LinkedFileError:
        raise MoveError(f"{rel}: is a symbolic link or lies in a linked folder") from None
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise MoveError(f"{rel}: not UTF-8") from None
    if text.startswith("\ufeff"):
        raise MoveError(f"{rel}: starts with a byte order mark; remove it by hand first")
    return text


def _old_schema(repo: Path) -> tuple[dict[str, dict], str | None, list[str]]:
    """The `[types.*]` of the old wiki-schema.toml ({} without the file or the table), its
    `anchors` (None if not set) and its `ignore` globs ([] if not set)."""
    path = repo / SCHEMA_FILE
    if not path.exists():
        return {}, None, []
    try:
        data = tomllib.loads(_read(repo, SCHEMA_FILE))
    except tomllib.TOMLDecodeError as error:
        raise MoveError(f"{SCHEMA_FILE}: invalid TOML: {error}") from None
    types = data.get("types", {})
    if not isinstance(types, dict) or not all(isinstance(v, dict) for v in types.values()):
        raise MoveError(f"{SCHEMA_FILE}: [types] is not a table of tables")
    anchors = data.get("anchors")
    if anchors is not None and anchors not in FORGES:
        raise MoveError(f"{SCHEMA_FILE}: anchors {anchors!r} is none of {', '.join(FORGES)}")
    ignore = data.get("ignore", [])
    if not isinstance(ignore, list) or not all(isinstance(g, str) for g in ignore):
        raise MoveError(f"{SCHEMA_FILE}: ignore is not a list of strings")
    return types, anchors, ignore


def _matches(rel: str, globs: list[str]) -> list[str]:
    """Those of `globs` that match the path `rel` as Thalamus' wiki check matches its `ignore`
    (pages.is_ignored: PurePosixPath.full_match)."""
    return [glob for glob in globs if PurePosixPath(rel).full_match(glob)]


def _underscore_glob(glob: str) -> bool:
    """Whether `glob` is about files whose name starts with `_` (the old `**/_*.md`, which kept
    the templates out of the check): the templates now live in _templates/, which the new
    schema ignores."""
    return PurePosixPath(glob).name.startswith("_")


def _new_schema(anchors: str | None, old_ignore: list[str]) -> str:
    """Spine's wiki-schema.toml (render_wiki_schema) with the old `ignore` globs it does not
    have yet added to its `ignore`, but for the underscore ones (_underscore_glob)."""
    text = render_wiki_schema(anchors)
    match = re.search(r"^ignore = (\[.*\])$", text, re.MULTILINE)
    if match is None:
        raise MoveError("internal error: Spine's wiki-schema.toml has no one-line ignore")
    ignore = json.loads(match[1])
    ignore += [glob for glob in dict.fromkeys(old_ignore)
               if glob not in ignore and not _underscore_glob(glob)]
    text = (text[:match.start(1)] + json.dumps(ignore, ensure_ascii=False)
            + text[match.end(1):])
    try:
        if tomllib.loads(text).get("ignore") != ignore:
            raise ValueError
    except (tomllib.TOMLDecodeError, ValueError):
        raise MoveError("internal error: the ignore globs do not fit into wiki-schema.toml") \
            from None
    return text


def _path_type(type_name: str) -> str:
    """`type_name`, which names a file in _templates/: a plain name, else MoveError."""
    if not _TYPE_NAME.fullmatch(type_name):
        raise MoveError(f"{SCHEMA_FILE}: type {type_name!r} cannot name a template file (only "
                        f"letters, digits, '_' and '-', not first)")
    return type_name


def _stale_after(types: dict[str, dict], type_name: object) -> int | str | None:
    """`stale_after` for a page of `type_name`: from the type's own max_age_days, else None."""
    if not isinstance(type_name, str) or type_name not in types:
        return None
    days = types[type_name].get("max_age_days")
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        return None
    return "never" if days >= _NEVER_FROM else days


def _strings(rule: dict, key: str) -> list[str]:
    values = rule.get(key, [])
    return [v for v in values if isinstance(v, str)] if isinstance(values, list) else []


# --- front matter, line by line -------------------------------------------------------------

def _split(text: str) -> tuple[list[str], int | None, str]:
    """The lines of `text` (split at \\n, \\r stays on them), the index of the closing `---`
    (None without front matter) and the line end the head uses ("\\r\\n" or "\\n")."""
    lines = text.split("\n")
    end = front_matter_end(lines)
    if end is None and lines[0].rstrip() == "---":
        raise MoveError("the front matter is opened by --- but never closed")
    return lines, end, "\r\n" if lines[0].endswith("\r") else "\n"


def _key(line: str) -> str | None:
    match = _KEY.match(line)
    return match["key"] if match else None


def _renamed(line: str, key: str) -> str:
    """The front matter line `line` with its key (as _key reads it, quotes kept) named `key`."""
    match = _KEY.match(line)
    return line[:match.start("key")] + key + line[match.end("key"):]


def _head(text: str) -> list[str]:
    """The front matter lines of `text` between the `---` lines; [] without front matter."""
    lines, end, _ = _split(text)
    return lines[1:end] if end is not None else []


def _raw(text: str, key: str) -> str | None:
    """The value of the last top-level front matter line `key:` as written (stripped); None
    without one."""
    lines = [line for line in _head(text) if _key(line) == key]
    return lines[-1].partition(":")[2].strip() if lines else None


def _scalar(raw: str) -> str | None:
    """A front matter value as YAML reads a plain or quoted one-line scalar: the quotes and a
    trailing comment gone; None for anything else (a list, a map, an anchor ...)."""
    if match := re.fullmatch(r"'((?:[^']|'')*)'\s*(?:#.*)?", raw):
        return match[1].replace("''", "'")
    if match := re.fullmatch(r'"([^"\\]*)"\s*(?:#.*)?', raw):
        return match[1]
    value = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    if not value or value[0] in "[]{}&*!|>%@`,#'\"":
        return None
    return value


def _convert(text: str, *, author: str | None, stale_after: int | str | None,
             type_to: str | None, tag: str | None = None) -> str:
    """`text` with its head changed: `author` (if given) as the first line, `tags: [tag]` (if
    `tag` is given and the head has no `tags`) after it, each `type` line renamed to `type_to`
    (None: removed), `stale_after` (if given and the head has none) as the last line. A text
    without front matter gets a head with these lines (if any)."""
    lines, end, eol = _split(text)
    r = "\r" if eol == "\r\n" else ""
    if end is None:
        head = []
        if author is not None:
            head.append(front_matter_line("author", author))
        if tag is not None:
            head.append(front_matter_line("tags", [tag]))
        if stale_after is not None:
            head.append(front_matter_line("stale_after", stale_after))
        if not head:
            return text
        return "".join(f"{line}{eol}" for line in ["---", *head, "---"]) + text
    keys = [_key(line) for line in lines[1:end]]
    if type_to is not None and "type" in keys and type_to in keys:
        raise MoveError(f"the front matter has both type and {type_to}")
    head = []
    for line, key in zip(lines[1:end], keys, strict=True):
        if key == "type":
            if type_to is None:
                continue
            line = _renamed(line, type_to)
        head.append(line)
    if tag is not None and "tags" not in keys:
        head.insert(0, front_matter_line("tags", [tag]) + r)
    if author is not None:
        head.insert(0, front_matter_line("author", author) + r)
    if stale_after is not None and "stale_after" not in keys:
        head.append(front_matter_line("stale_after", stale_after) + r)
    return "\n".join([lines[0], *head, *lines[end:]])


# --- template bodies ------------------------------------------------------------------------

def _section_key(heading: str) -> str:
    """A section name as Thalamus' wiki check compares it (rules.section_key): case ignored,
    without a trailing ':' and a trailing '(…)'."""
    text = re.sub(r"\s*\([^()]*\)$", "", heading.strip().rstrip(":").rstrip())
    return text.rstrip(":").strip().casefold()


def _fact_key(line: str) -> str | None:
    """The key of a fact line as Thalamus reads it; None for any other line."""
    match = _FACT.match(line)
    key = match[1].strip().rstrip(":").strip() if match else ""
    return key or None


def _h2(line: str) -> str | None:
    """The title of a `##` heading as Thalamus reads it; None for any other line."""
    match = _HEADING.fullmatch(line) if len(line) < _HEADING_MAX else None
    return match[2].strip() if match and len(match[1]) == 2 else None


def _unbold(line: str) -> str:
    """The fact line `line` with the `**` around its key gone: `- **K**: v` -> `- K: v`."""
    match = _FACT.match(line)
    return line[:match.start(1) - 2] + match[1] + line[match.end(1) + 2:]


def _body(text: str) -> list[tuple[str, bool]]:
    """The lines of the body of `text`, each with whether it lies in fenced code (a fence line
    counts as code), as Thalamus reads them."""
    out, fenced = [], False
    for line in text[front_matter_length(text):].split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            out.append((line, True))
        else:
            out.append((line, fenced))
    return out


def _keep_required(text: str, rule: dict) -> str:
    """`text` (a template) with only what `rule` (an old type) required still required: a `##`
    heading that is none of its `sections` made `###`, a fact line whose key is none of its
    `keys` made a plain list item. Every other byte stays."""
    sections = {_section_key(s) for s in _strings(rule, "sections")}
    keys = {k.casefold() for k in _strings(rule, "keys")}
    lines = []
    for line, code in _body(text):
        if not code and (title := _h2(line)) is not None and _section_key(title) not in sections:
            line = "#" + line
        elif not code and (key := _fact_key(line)) is not None and key.casefold() not in keys:
            line = _unbold(line)
        lines.append(line)
    return text[:front_matter_length(text)] + "\n".join(lines)


def _outline(text: str) -> tuple[list[str], list[str]]:
    """The `##` headings and the fact keys of the body of `text`, outside fenced code."""
    sections, keys = [], []
    for line, code in _body(text):
        if code:
            continue
        if (title := _h2(line)) is not None:
            sections.append(title)
        elif (key := _fact_key(line)) is not None:
            keys.append(key)
    return sections, keys


# --- the check of every new text ------------------------------------------------------------

def _check_kept(old: str, new: str, type_to: str | None, *, template: bool = False) -> None:
    """Refuse a new text that changed more than allowed: the old head's lines, `type` renamed
    to `type_to` (or dropped), in the same order in the new head, with only `author`, `tags`
    (not in a `template`) and `stale_after` lines added, each once; the body (everything after
    the front matter) byte for byte the same, a `template`'s body line by line the same or a
    `##` heading made `###` or a fact line made a plain item."""
    old_body, new_body = old[front_matter_length(old):], new[front_matter_length(new):]
    if template:
        pairs = list(zip(old_body.split("\n"), new_body.split("\n"), strict=False))
        same = len(pairs) == old_body.count("\n") + 1 == new_body.count("\n") + 1 and all(
            a == b or (b == "#" + a and _h2(a) is not None)
            or (_fact_key(a) is not None and b == _unbold(a)) for a, b in pairs)
    else:
        same = old_body == new_body
    if not same:
        raise MoveError("internal error: the body would change; nothing written")
    old_head, new_head = _head(old), _head(new)
    expected = []
    for line in old_head:
        if _key(line) == "type":
            if type_to is None:
                continue
            line = _renamed(line, type_to)
        expected.append(line)
    addable = ({"author", "stale_after"} | (set() if template else {"tags"})) - {
        _key(line) for line in old_head}
    kept = [line for line in new_head if _key(line) not in addable]
    added = [_key(line) for line in new_head if _key(line) in addable]
    if kept != expected or len(added) != len(set(added)):
        raise MoveError("internal error: the head would change beyond its new lines; nothing "
                        "written")


def _check_targets(repo: Path, plan: Plan, present: set[str]) -> None:
    """Refuse targets that clash: two that differ only in case (one would overwrite the other
    on a case-insensitive disk), a new one that differs only in case from a tracked file, a
    new one where an untracked (ignored) file or folder is, or one git ignores."""
    taken = {rel.casefold(): rel for rel in present}
    seen: dict[str, str] = {}
    new = []
    for rel in sorted(plan.texts):
        key = rel.casefold()
        if key in seen:
            raise MoveError(f"{seen[key]} and {rel} differ only in case; rename one by hand "
                            f"first")
        seen[key] = rel
        if rel in present:
            continue
        new.append(rel)
        if key in taken:
            raise MoveError(f"{rel} would clash with the tracked {taken[key]} (they differ only "
                            f"in case); rename it by hand first")
        parts = PurePosixPath(rel).parts
        for depth in range(1, len(parts) + 1):
            path = repo.joinpath(*parts[:depth])
            folder = depth < len(parts)
            if not os.path.lexists(path) or (folder and path.is_dir()
                                             and not path.is_symlink()):
                continue
            if folder:
                raise MoveError(f"{'/'.join(parts[:depth])} is no folder, but {rel} goes there; "
                                f"move it away first")
            raise MoveError(f"{rel} is there already, untracked (maybe ignored by git); move "
                            f"it away first")
    if ignored := _ignored(repo, new):
        raise MoveError(f"git ignores {', '.join(ignored)}; change the .gitignore first")


# --- the plan -------------------------------------------------------------------------------

def _is_page(rel: str) -> bool:
    path = PurePosixPath(rel)
    return (path.suffix == ".md" and rel not in _SKIP_NAMES
            and not any(part.startswith("_") for part in path.parts))


def _folder_tag(rel: str) -> tuple[str | None, str | None]:
    """(the tag, the first folder) of the page `rel`: the first folder normalised like a label
    when that is one valid topic segment, else None; (None, None) for a page at the top."""
    parts = PurePosixPath(rel).parts
    if len(parts) < 2:
        return None, None
    tag = normalize_label(parts[0])
    return (tag if TAG_SLUG.fullmatch(tag) else None), parts[0]


def _no_topic(text: str) -> str:
    """Why the own `tags` of the page `text` give it no topic as Spine reads them
    (spine/wiki/sources.py: parse_page_front_matter, the strings of a list, each normalised like
    a label); "" when they give one."""
    try:
        front = parse_page_front_matter(text)
    except FrontMatterError as error:
        return f"Spine cannot read the front matter: {error}"
    if "tags" not in front:
        return "the key is quoted: Spine reads no tags"
    value = front["tags"]
    if value in (None, "", []):
        return "empty"
    if not isinstance(value, list):
        return f"no list: {value}"
    labels = [normalize_label(tag) for tag in value if isinstance(tag, str)]
    if not any(TAG_SLUG.fullmatch(label) or TOPIC_PATH.fullmatch(label) for label in labels):
        return "no valid tag"
    return ""


def _top_links(pages: dict[str, str]) -> list[str]:
    """`<page> -> <link>` for each link in the body of a page (new path -> text) to a file of
    _TOP_MOVES at the top."""
    out = []
    for rel, text in sorted(pages.items()):
        for href in dict.fromkeys(hrefs(text[front_matter_length(text):])):
            if link_target(href, rel) in _TOP_MOVES:
                out.append(f"{rel} -> {href}")
    return out


def _template_target(rel: str, types: dict[str, dict]) -> tuple[str, str] | None:
    """(type, new path) for a template file `rel` of a type the old schema knows, None for any
    other file. Only the file name may start with `_` (no file below `_templates/`, `_meta/` and
    the like)."""
    path = PurePosixPath(rel)
    if any(part.startswith("_") for part in path.parts[:-1]):
        return None
    if rel == _ROOT_TEMPLATE:
        default = [name for name, rule in types.items() if rule.get("paths") == ["**"]]
        if not default:
            return None
        if len(default) > 1:
            raise MoveError(f"{rel}: needs exactly one type with paths = [\"**\"] in "
                            f"{SCHEMA_FILE} (found {len(default)})")
        return default[0], f"{TEMPLATES}/{_path_type(default[0])}.md"
    match = _TYPE_TEMPLATE.fullmatch(path.name)
    if match is None or match["type"] not in types:
        return None
    return match["type"], f"{TEMPLATES}/{match['type']}.md"


def _generated_template(rule: dict, stale_after: int | str | None) -> str:
    sections, keys = _strings(rule, "sections"), _strings(rule, "keys")
    blocks = []
    for index, section in enumerate(sections or [None]):
        lines = [f"## {section}"] if section is not None else []
        if index == 0:
            lines += [f"- **{key}**: " for key in keys]
        if lines:
            blocks.append("\n".join(lines) + "\n")
    body = "\n".join(blocks)
    if stale_after is None:
        return body
    return f"---\n{front_matter_line('stale_after', stale_after)}\n---\n{body}"


def _template_notes(repo: Path, plan: Plan, present: set[str]) -> list[str]:
    """For each template the moved pages name: those of them that lack its `##` sections (the
    wiki check's SECTION errors) or its keys (KEYS warnings) once the wiki is moved."""
    notes = []
    by_template: dict[str, list[str]] = {}
    for rel, text in plan.texts.items():
        raw = _raw(text, "template") if _is_page(rel) else None
        template = _scalar(raw) if raw is not None else None
        if template is not None:
            by_template.setdefault(template, []).append(rel)
    for template, pages in sorted(by_template.items()):
        path = f"{TEMPLATES}/{template}.md"
        text = plan.texts.get(path) or (_read(repo, path) if path in present else None)
        if text is None:
            notes.append(f"note: {len(pages)} page(s) name template {template!r}, but there is "
                         f"no {path}")
            continue
        sections, keys = _outline(text)
        lacking = []
        for rel in sorted(pages):
            have_sections, have_keys = _outline(plan.texts[rel])
            have = {_section_key(h) for h in have_sections}
            gaps = [f"## {s}" for s in sections if _section_key(s) not in have]
            gaps += [f"**{k}**" for k in keys
                     if k.casefold() not in {h.casefold() for h in have_keys}]
            if gaps:
                lacking.append(f"  {rel}: {', '.join(gaps)}")
        if lacking:
            notes.append(f"note: {len(lacking)} of {len(pages)} page(s) with template: "
                         f"{template} lack parts of {path} (the wiki check: a missing section is "
                         f"a SECTION error, a missing key a KEYS warning):")
            notes += lacking
    return notes


def _template_gaps(text: str, rule: dict) -> list[str]:
    """What the old type `rule` required that the template `text` lacks: `## <section>`,
    `**<key>**`, compared as Thalamus' wiki check compares them."""
    sections, keys = _outline(text)
    have = {_section_key(s) for s in sections}
    have_keys = {k.casefold() for k in keys}
    return ([f"## {s}" for s in _strings(rule, "sections") if _section_key(s) not in have]
            + [f"**{k}**" for k in _strings(rule, "keys") if k.casefold() not in have_keys])


def _dropped_checks(old: dict, new: dict) -> list[str]:
    """The checks of the old wiki-schema.toml `old` (parsed) that the new one `new` lacks: in
    `[frontmatter]` the required keys, the property rules and the other settings (such as
    `additionalProperties`) the new one does not have alike, leaving out `type` (it becomes
    `template`, checked against _templates/); per type its `frontmatter` and `skip_rules`; a
    top-level `max_age_days` the new one does not set."""
    show = lambda value: json.dumps(value, ensure_ascii=False)
    out = []
    front, new_front = old.get("frontmatter", {}), new.get("frontmatter", {})
    if isinstance(front, dict) and isinstance(new_front, dict):
        required = [key for key in front.get("required", [])
                    if key != "type" and key not in new_front.get("required", [])]
        if required:
            out.append(f"[frontmatter] required: {', '.join(map(str, required))}")
        new_props = new_front.get("properties", {})
        for key, rule in (front.get("properties") or {}).items():
            if key != "type" and new_props.get(key) != rule:
                out.append(f"[frontmatter] {key}: {show(rule)}")
        for key, value in front.items():
            if key not in ("required", "properties") and new_front.get(key) != value:
                out.append(f"[frontmatter] {key} = {show(value)}")
    for name, rule in (old.get("types") or {}).items():
        if isinstance(rule, dict):
            for key in ("frontmatter", "skip_rules"):
                if rule.get(key):
                    out.append(f"[types.{name}] {key} = {show(rule[key])}")
    if "max_age_days" in old and new.get("max_age_days") != old["max_age_days"]:
        out.append(f"max_age_days = {show(old['max_age_days'])} (the new schema sets none: "
                   f"Thalamus' own default counts)")
    return out


def _listed(title: str, items: list[str]) -> list[str]:
    return [f"note: {title}:", *(f"  {item}" for item in items)] if items else []


def plan_move(repo: Path, name: str) -> Plan:
    settings = WikiSettings(maintainer=name, accepts=("facts",), pages=True, agents=False)
    types, anchors, old_ignore = _old_schema(repo)
    plan = Plan()
    files = _tracked(repo)
    present = set(files)
    with_author, untyped, unknown, ignored, underscore = [], [], [], [], []
    own_tags, no_topic, no_tag, top, nested = [], [], [], [], []
    by_tag: dict[str, int] = {}
    pages: dict[str, str] = {}               # every page once moved: new path -> its text
    for rel in files:
        globs = _matches(rel, old_ignore)
        moved = _TOP_MOVES.get(rel)
        if _is_page(rel) or moved:
            if globs and not moved:
                ignored.append(rel)           # left as before
                continue
            old = _read(repo, rel)
            target = moved or rel
            try:
                _, end, _ = _split(old)
                head = _head(old)
                raw = _raw(old, "type")
                type_name = _scalar(raw) if raw is not None else None
                has_tags = any(_key(line) == "tags" for line in head)
                tag, folder = _folder_tag(rel)
                if any(_key(line) == "author" for line in head):
                    with_author.append(rel + (f" (still has type: {raw})" if raw is not None
                                              else "") + (" (no tags)" if folder and not has_tags
                                                          else "")
                                       + (f" (moves to {moved} as it is)" if moved else ""))
                    new = old                 # a page with an author stays as it is
                elif tag is not None and not has_tags and any(
                        _NESTED_TAGS.match(line) for line in head):
                    nested.append(rel)        # left as before
                    pages[rel] = old
                    continue
                else:
                    if raw is None:
                        untyped.append(target + ("" if end is not None else " (no front matter)"))
                    elif type_name not in types:
                        unknown.append(f"{target} (type: {raw})")
                    if has_tags:
                        why = _no_topic(old)
                        (no_topic if why else own_tags).append(target + (f" ({why})" if why
                                                                         else ""))
                        tag = None
                    elif folder is None:
                        top.append(target)
                    elif tag is None:
                        no_tag.append(f"{target} (folder {folder!r})")
                    else:
                        by_tag[tag] = by_tag.get(tag, 0) + 1
                    new = _convert(old, author=name, stale_after=_stale_after(types, type_name),
                                   type_to="template", tag=tag)
                    _check_kept(old, new, "template")
            except MoveError as error:
                raise MoveError(f"{rel}: {error}") from None
            pages[target] = new
            if moved:
                clash = [p for p in (*present, *plan.moves.values())
                         if p.casefold() == moved.casefold()]
                if clash:
                    raise MoveError(f"{rel}: Spine's wiki sink writes {rel}, so the old one moves "
                                    f"to {moved}, but {clash[0]} is there already; rename or "
                                    f"remove it by hand first")
                plan.moves[rel] = moved
                plan.texts[moved], plan.old[rel] = new, old
            elif new != old:
                plan.texts[rel], plan.old[rel] = new, old
            continue
        path = PurePosixPath(rel)
        target = _template_target(rel, types)
        if target is None or any(not _underscore_glob(glob) for glob in globs):
            if path.suffix == ".md" and path.name.startswith("_") and not any(
                    part.startswith("_") for part in path.parts[:-1]):
                (ignored if globs else underscore).append(rel)     # left as before
            continue
        type_name, new_rel = target
        clash = [p for p in (*present, *plan.moves.values()) if p.casefold() == new_rel.casefold()]
        if clash:
            raise MoveError(f"{rel}: {new_rel} would clash with {clash[0]}; merge or rename by "
                            f"hand first")
        old = _read(repo, rel)
        try:
            new = _convert(old, author=None, stale_after=_stale_after(types, type_name),
                           type_to=None)
            new = _keep_required(new, types.get(type_name, {}))
            _check_kept(old, new, None, template=True)
        except MoveError as error:
            raise MoveError(f"{rel}: {error}") from None
        plan.moves[rel] = new_rel
        plan.texts[new_rel], plan.old[rel] = new, old
        if lacks := _template_gaps(new, types.get(type_name, {})):
            plan.notes.append(f"note: {new_rel} (from {rel}) lacks what the old type "
                              f"{type_name!r} required: {', '.join(lacks)}; pages with template: "
                              f"{type_name} are no longer checked for it")
    for type_name, rule in types.items():
        if not (_strings(rule, "sections") or _strings(rule, "keys")):
            continue
        new_rel = f"{TEMPLATES}/{_path_type(type_name)}.md"
        if new_rel in present or new_rel in plan.texts:
            continue                          # it has a template file
        plan.texts[new_rel] = _generated_template(rule, _stale_after(types, type_name))
    plan.notes += _listed("pages that already have an author and stay as they are", with_author)
    if by_tag:
        plan.notes.append("note: tags from the first folder: " + ", ".join(
            f"{tag} ({count} page(s))" for tag, count in sorted(by_tag.items())))
    plan.notes.append(f"note: Spine's wiki sink writes {', '.join(_TOP_MOVES)} from its first run "
                      f"on (pages = true in {SETTINGS_FILE})" + ("; the old ones move: " + ", ".join(
                          f"{old} -> {new}" for old, new in plan.moves.items()
                          if old in _TOP_MOVES) if set(plan.moves) & set(_TOP_MOVES) else ""))
    plan.notes += _listed(f"links to {', '.join(_TOP_MOVES)} at the top (they will point to "
                          f"Spine's files; page bodies stay as they are)", _top_links(pages))
    plan.notes += _listed("pages at the top (no tags: INDEX.md lists them without a topic)", top)
    plan.notes += _listed("pages whose first folder gives no valid tag (no tags: tag them by "
                          "hand)", no_tag)
    plan.notes += _listed("pages left as before: a `tags:` below another key and none at the "
                          "top (Spine would read it as the page's tags); fix the head by hand",
                          nested)
    plan.notes += _listed("pages that keep their own tags", own_tags)
    plan.notes += _listed("pages that keep their own tags but get no topic from them (INDEX.md "
                          "lists them without a topic)", no_topic)
    plan.notes += _listed("pages without a type (no template, no stale_after)", untyped)
    plan.notes += _listed(f"types {SCHEMA_FILE} does not know (no stale_after)", unknown)
    if ignored:
        plan.notes.append(f"note: left as before (ignored by the old {SCHEMA_FILE}): "
                          f"{', '.join(ignored)}")
    if underscore:
        plan.notes.append(f"note: left as before (no template of a type the old {SCHEMA_FILE} "
                          f"knows): {', '.join(underscore)}")
    schema = _new_schema(anchors, old_ignore)
    new_ignore = tomllib.loads(schema)["ignore"]
    if checked := [rel for rel in (*ignored, *underscore) if not _matches(rel, new_ignore)]:
        plan.notes.append(f"note: the new {SCHEMA_FILE} no longer ignores {', '.join(checked)}: "
                          f"Thalamus' wiki check reads them now; move or remove them by hand")
    plan.notes += _template_notes(repo, plan, present)
    if SCHEMA_FILE in present:
        plan.notes += _listed(f"checks of the old {SCHEMA_FILE} that Spine's schema (the same "
                              f"for every wiki) drops",
                              _dropped_checks(tomllib.loads(_read(repo, SCHEMA_FILE)),
                                              tomllib.loads(schema)))
    if SETTINGS_FILE not in present:
        plan.texts[SETTINGS_FILE] = dump_settings(settings)
    else:
        plan.notes.append(f"note: {SETTINGS_FILE} is there and stays as it is")
    old_schema = _read(repo, SCHEMA_FILE) if SCHEMA_FILE in present else None
    if old_schema != schema:
        plan.texts[SCHEMA_FILE] = schema
        if old_schema is not None:
            plan.old[SCHEMA_FILE] = old_schema
    _check_targets(repo, plan, present)
    return plan


# --- output ---------------------------------------------------------------------------------

def _diff_lines(text: str) -> list[str]:
    if not text:
        return []
    lines = [line + "\n" for line in text.split("\n")]
    if lines[-1] == "\n":
        lines.pop()                       # the text ended with a line end
    else:
        lines[-1] = lines[-1][:-1] + "\n\\ No newline at end of file\n"
    return lines


def render_diff(plan: Plan) -> str:
    out: list[str] = []
    moved_to = {new: old for old, new in plan.moves.items()}
    for rel in sorted(set(plan.texts) | set(plan.moves)):
        if rel in plan.moves:
            continue                      # shown under its new path
        old_rel = moved_to.get(rel, rel)
        old = plan.old.get(old_rel)
        new = plan.texts[rel]
        if rel in moved_to:
            out += [f"diff --git a/{old_rel} b/{rel}\n", f"rename from {old_rel}\n",
                    f"rename to {rel}\n"]
        elif old is None:
            out += [f"diff --git a/{rel} b/{rel}\n", "new file\n"]
        else:
            out.append(f"diff --git a/{rel} b/{rel}\n")
        out += difflib.unified_diff(_diff_lines(old or ""), _diff_lines(new),
                                    "/dev/null" if old is None else f"a/{old_rel}", f"b/{rel}")
    return "".join(out)


# --- writing --------------------------------------------------------------------------------

def apply(repo: Path, plan: Plan) -> None:
    for rel, text in plan.texts.items():
        path = repo / rel
        try:
            refuse_linked(repo, path)
        except LinkedFileError:
            raise MoveError(f"{rel}: would be written through a symbolic link") from None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    if plan.moves:
        _git(repo, "rm", "--quiet", "--", *plan.moves)
    _git(repo, "add", "--", *plan.texts)
    _git(repo, "commit", "--quiet", "-m", COMMIT_MESSAGE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="One-off: move a clone of the facts wiki to the page model.")
    parser.add_argument("clone", type=Path, help="a clean clone of the facts wiki")
    parser.add_argument("--name", required=True,
                        help="the human's name: author of every page and maintainer")
    parser.add_argument("--commit", action="store_true",
                        help="write the changes and commit them (no push)")
    args = parser.parse_args(argv)
    try:
        repo = check_repo(args.clone)
        _check_clean(repo)
        plan = plan_move(repo, args.name)
    except (MoveError, WikiRepoError, WikiSettingsError, OSError) as error:
        print(f"facts wiki: {error}", file=sys.stderr)
        return 1
    if not plan.texts:
        print("facts wiki: nothing to change")
        return 0
    sys.stdout.write(render_diff(plan))
    for note in plan.notes:
        print(note)
    pages = len([rel for rel in plan.texts if _is_page(rel)])
    templates = len([rel for rel in plan.moves if rel not in _TOP_MOVES])
    verb = "written" if args.commit else "would be written"
    print(f"\n{pages} page(s), {templates} moved template(s), "
          f"{len(plan.texts)} file(s) {verb} in all")
    if not args.commit:
        print("dry run: nothing written; rerun with --commit")
        print(_AFTER)
        return 0
    try:
        apply(repo, plan)
    except (MoveError, OSError) as error:
        print(f"facts wiki: {error}", file=sys.stderr)
        print("nothing was pushed; reset the clone (git reset --hard; git clean -fd) and look",
              file=sys.stderr)
        return 1
    print(f"committed: {COMMIT_MESSAGE} (not pushed)")
    print(_AFTER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
