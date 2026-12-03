"""One-off: move the facts wiki (a clone of it) to the page model (spec 2026-12-03 §9). Not part
of the package, no CLI command; run once, then keep for the record.

    uv run python docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py CLONE --name NAME
    uv run python docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py CLONE --name NAME --commit

Without --commit: a unified diff of every change, nothing written. With --commit: the changes
written, moved files removed, one commit, no push (the human looks and pushes). A clone with
uncommitted changes (untracked files too) is refused. A second run on the moved wiki changes
nothing.

Per tracked `*.md` file, except README.md, INDEX.md, SCHEMA.md and paths with a segment that
starts with `_` (as the facts page index picks pages, spine/facts/edits.py):
- a page that has `author` stays as it is;
- else `author: "<name>"` becomes its first front matter line, `type: X` becomes `template: X`
  (the rest of the line as written), and `stale_after` is added when the page's `type` (its front
  matter's) has an own `max_age_days` in the old wiki-schema.toml and the page has no
  `stale_after` yet (>= 3650: "never", else the number);
- a page without front matter gets one with `author` only.
Templates: `_template.md` -> `_templates/<the type with paths = ["**"]>.md`,
`**/_<type>_template.md` -> `_templates/<type>.md`, their `type` line dropped and `stale_after`
added as for their pages; every type with `sections`/`keys` and no template file gets a generated
`_templates/<type>.md` (`## <section>`, `- **<key>**: `). `_meta/wiki.toml` (when missing) and
the new `wiki-schema.toml` (Spine's template, the old file's anchor rule kept) are written.

Only front matter lines change; every other byte of a file stays (facts are sacred): each new
text is checked against the old one before anything is shown or written.
"""

from __future__ import annotations

import argparse
import difflib
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from spine.facts.edits import front_matter_length
from spine.wiki.chatfile import (FrontMatterError, front_matter_end, front_matter_line,
                                 parse_front_matter)
from spine.wiki.forges import FORGES
from spine.wiki.git import WikiRepoError
from spine.wiki.pagefile import render_wiki_schema
from spine.wiki.repo import LinkedFileError, check_repo, refuse_linked
from spine.wiki.settings import SETTINGS_FILE, WikiSettings, WikiSettingsError, dump_settings

COMMIT_MESSAGE = "facts wiki: page model (author, templates, _meta/wiki.toml)"
SCHEMA_FILE = "wiki-schema.toml"
TEMPLATES = "_templates"
_SKIP_NAMES = ("README.md", "INDEX.md", "SCHEMA.md")
_ROOT_TEMPLATE = "_template.md"
_TYPE_TEMPLATE = re.compile(r"_(?P<type>[A-Za-z0-9][A-Za-z0-9_-]*)_template\.md")
# "- **Key**: Value" (or "* ", or a task item), as Thalamus reads a fact.
_FACT = re.compile(r"\s*[-*]\s+(?:\[[ xX]\]\s+)?\*\*(.+?)\*\*\s*:?\s*(.*)$")
_NEVER_FROM = 3650           # max_age_days from here on: the page does not go stale
# A front matter line of a top-level key (no indent): the key, then the colon.
_KEY = re.compile(r"(?P<key>[A-Za-z_][A-Za-z0-9_-]*)[ \t]*:")


class MoveError(Exception):
    """The clone cannot be moved as it is; the message says why (fix it by hand first)."""


@dataclass
class Plan:
    texts: dict[str, str] = field(default_factory=dict)      # path -> new text (changed or new)
    old: dict[str, str] = field(default_factory=dict)        # path -> old text, for the diff
    moves: dict[str, str] = field(default_factory=dict)      # old path -> new path
    notes: list[str] = field(default_factory=list)


# --- git ------------------------------------------------------------------------------------

def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if done.returncode != 0:
        raise MoveError(f"git {' '.join(args)} failed: "
                        f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode("utf-8")


def _check_clean(repo: Path) -> None:
    if _git(repo, "status", "--porcelain", "--untracked-files=all").strip():
        raise MoveError(f"{repo} has uncommitted changes (or untracked files); commit or remove "
                        f"them first, or use a fresh clone")


def _tracked(repo: Path) -> list[str]:
    return sorted(p for p in _git(repo, "ls-files", "-z").split("\0") if p)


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
    if text.startswith("﻿"):
        raise MoveError(f"{rel}: starts with a byte order mark; remove it by hand first")
    return text


def _old_types(repo: Path) -> tuple[dict[str, dict], str | None]:
    """The `[types.*]` of the old wiki-schema.toml ({} without the file or the table) and its
    `anchors` (None if not set)."""
    path = repo / SCHEMA_FILE
    if not path.exists():
        return {}, None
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
    return types, anchors


def _stale_after(types: dict[str, dict], type_name: object) -> int | str | None:
    """`stale_after` for a page of `type_name`: from the type's own max_age_days, else None."""
    if not isinstance(type_name, str) or type_name not in types:
        return None
    days = types[type_name].get("max_age_days")
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        return None
    return "never" if days >= _NEVER_FROM else days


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


def _front(text: str) -> dict:
    try:
        return parse_front_matter(text)
    except FrontMatterError as error:
        raise MoveError(f"front matter cannot be read: {error}") from None


def _convert(text: str, *, author: str | None, stale_after: int | str | None,
             type_to: str | None) -> str:
    """`text` with its head changed: `author` (if given) as the first line, each `type` line
    renamed to `type_to` (None: removed), `stale_after` (if given and the head has none) as the
    last line. A text without front matter gets a head with these lines (if any)."""
    lines, end, eol = _split(text)
    r = "\r" if eol == "\r\n" else ""
    if end is None:
        head = []
        if author is not None:
            head.append(front_matter_line("author", author))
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
            line = type_to + line[len("type"):]
        head.append(line)
    if author is not None:
        head.insert(0, front_matter_line("author", author) + r)
    if stale_after is not None and "stale_after" not in keys:
        head.append(front_matter_line("stale_after", stale_after) + r)
    return "\n".join([lines[0], *head, *lines[end:]])


def _check_kept(old: str, new: str, type_to: str | None) -> None:
    """Refuse a new text that changed more than its head lines allow: the body (everything after
    the front matter) byte for byte the same, and the old head's lines, `type` renamed to
    `type_to` (or dropped), in the same order in the new head, with only `author` and
    `stale_after` lines added."""
    old_body, new_body = old[front_matter_length(old):], new[front_matter_length(new):]
    if old_body != new_body:
        raise MoveError("internal error: the body would change; nothing written")
    old_lines, old_end, _ = _split(old)
    new_lines, new_end, _ = _split(new)
    old_head = old_lines[1:old_end] if old_end is not None else []
    new_head = new_lines[1:new_end] if new_end is not None else []
    expected = []
    for line in old_head:
        if _key(line) == "type":
            if type_to is None:
                continue
            line = type_to + line[len("type"):]
        expected.append(line)
    addable = {"author", "stale_after"} - {_key(line) for line in old_head}
    kept = [line for line in new_head if _key(line) not in addable]
    added = [_key(line) for line in new_head if _key(line) in addable]
    if kept != expected or len(added) != len(set(added)):
        raise MoveError("internal error: the head would change beyond its new lines; nothing "
                        "written")


# --- the plan -------------------------------------------------------------------------------

def _is_page(rel: str) -> bool:
    path = PurePosixPath(rel)
    return (path.suffix == ".md" and path.name not in _SKIP_NAMES
            and not any(part.startswith("_") for part in path.parts))


def _template_target(rel: str, types: dict[str, dict]) -> tuple[str, str] | None:
    """(type, new path) for a template file `rel`, None for any other file. Only the file name
    may start with `_` (no file below `_templates/`, `_meta/` and the like)."""
    path = PurePosixPath(rel)
    if any(part.startswith("_") for part in path.parts[:-1]):
        return None
    if rel == _ROOT_TEMPLATE:
        default = [name for name, rule in types.items() if rule.get("paths") == ["**"]]
        if len(default) != 1:
            raise MoveError(f"{rel}: needs exactly one type with paths = [\"**\"] in "
                            f"{SCHEMA_FILE} (found {len(default)})")
        return default[0], f"{TEMPLATES}/{default[0]}.md"
    match = _TYPE_TEMPLATE.fullmatch(path.name)
    if match is None:
        return None
    return match["type"], f"{TEMPLATES}/{match['type']}.md"


def _generated_template(rule: dict, stale_after: int | str | None) -> str:
    sections = [s for s in rule.get("sections", []) if isinstance(s, str)]
    keys = [k for k in rule.get("keys", []) if isinstance(k, str)]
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


def _section_key(heading: str) -> str:
    """A section name as Thalamus' wiki check compares it (rules.section_key): case ignored,
    without a trailing ':' and a trailing '(…)'."""
    text = re.sub(r"\s*\([^()]*\)$", "", heading.strip().rstrip(":").rstrip())
    return text.rstrip(":").strip().casefold()


def _outline(text: str) -> tuple[list[str], list[str]]:
    """The `##` headings and the `- **Key**:` keys of the body of `text`, outside fenced code."""
    sections, keys, fenced = [], [], False
    for line in text[front_matter_length(text):].split("\n"):
        line = line.rstrip("\r")
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            sections.append(line[3:].strip())
        elif not fenced and (match := _FACT.match(line)):
            keys.append(match[1].strip().rstrip(":").strip())
    return sections, keys


def _template_notes(repo: Path, plan: Plan, present: set[str]) -> list[str]:
    """For each template the moved pages name: those of them that lack its `##` sections (the
    wiki check's SECTION errors) or its keys (KEYS warnings) once the wiki is moved."""
    notes = []
    by_template: dict[str, list[str]] = {}
    for rel, text in plan.texts.items():
        if _is_page(rel) and _split(text)[1] is not None:
            template = _front(text).get("template")
            if isinstance(template, str):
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


def plan_move(repo: Path, name: str) -> Plan:
    settings = WikiSettings(maintainer=name, accepts=("facts",), pages=False, agents=False)
    types, anchors = _old_types(repo)
    plan = Plan()
    files = _tracked(repo)
    present = set(files)
    for rel in files:
        if _is_page(rel):
            old = _read(repo, rel)
            try:
                front = _front(old) if _split(old)[1] is not None else {}
                if "author" in front:
                    continue                  # a page with an author stays as it is
                new = _convert(old, author=name, stale_after=_stale_after(types, front.get("type")),
                               type_to="template")
                _check_kept(old, new, "template")
            except MoveError as error:
                raise MoveError(f"{rel}: {error}") from None
            if new != old:
                plan.texts[rel], plan.old[rel] = new, old
            continue
        target = _template_target(rel, types)
        if target is None:
            continue
        type_name, new_rel = target
        if new_rel in present or new_rel in plan.moves.values():
            raise MoveError(f"{rel}: {new_rel} exists already; merge the two by hand first")
        old = _read(repo, rel)
        try:
            new = _convert(old, author=None, stale_after=_stale_after(types, type_name),
                           type_to=None)
            _check_kept(old, new, None)
        except MoveError as error:
            raise MoveError(f"{rel}: {error}") from None
        plan.moves[rel] = new_rel
        plan.texts[new_rel], plan.old[rel] = new, old
    for type_name, rule in types.items():
        new_rel = f"{TEMPLATES}/{type_name}.md"
        if not (rule.get("sections") or rule.get("keys")):
            continue
        if new_rel in present or new_rel in plan.texts:
            continue
        plan.texts[new_rel] = _generated_template(rule, _stale_after(types, type_name))
    plan.notes += _template_notes(repo, plan, present)
    if SETTINGS_FILE not in present:
        plan.texts[SETTINGS_FILE] = dump_settings(settings)
    else:
        plan.notes.append(f"note: {SETTINGS_FILE} is there and stays as it is")
    schema = render_wiki_schema(anchors)
    old_schema = _read(repo, SCHEMA_FILE) if SCHEMA_FILE in present else None
    if old_schema != schema:
        plan.texts[SCHEMA_FILE] = schema
        if old_schema is not None:
            plan.old[SCHEMA_FILE] = old_schema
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
    print(f"\n{pages} page(s), {len(plan.moves)} moved template(s), "
          f"{len(plan.texts)} file(s) written in all")
    if not args.commit:
        print("dry run: nothing written; rerun with --commit")
        return 0
    try:
        apply(repo, plan)
    except (MoveError, OSError) as error:
        print(f"facts wiki: {error}", file=sys.stderr)
        print("nothing was pushed; reset the clone (git reset --hard; git clean -fd) and look",
              file=sys.stderr)
        return 1
    print(f"committed: {COMMIT_MESSAGE} (not pushed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
