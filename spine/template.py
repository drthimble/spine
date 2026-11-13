# spine/template.py
"""Template and prompt files: string.Template text whose placeholders are checked when it is read.
The enrichment's prompts and the wiki's prompts and templates load through load_template; each
loader names the placeholders it allows and requires and the hint its messages give."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from string import Template


class TemplateFileError(ValueError):
    """Raised on a template or prompt file whose placeholders are wrong (not on an unreadable
    file); the message starts with the file."""


def load_template(path, *, allowed: Sequence[str], required: Sequence[str] = (), hint: str,
                  why: Mapping[str, str] | None = None) -> str:
    """Read a template or prompt file (UTF-8) and check its string.Template placeholders (`$name`
    or `${name}`; `$$` is a literal `$`; braces need no escaping). Raises TemplateFileError on the
    first of these that fails, in this order: every `$` starts a placeholder (the message names
    `hint`, the placeholders to use); every placeholder is one of `allowed` (the message names the
    unknown ones sorted and the allowed ones in their order); every name in `required` is used
    (the message names the first missing one in their order, with `why[name]` if `why` has it).
    Returns the text as written, placeholders not yet filled in. OSError and UnicodeDecodeError
    from reading the file propagate as-is."""
    template = Template(Path(path).read_text(encoding="utf-8"))
    if not template.is_valid():
        raise TemplateFileError(f"{path}: invalid placeholder (use {hint}; $$ for a literal $)")
    found = set(template.get_identifiers())
    unknown = sorted(f"${name}" for name in found - set(allowed))
    if unknown:
        names = ", ".join(unknown)
        listed = ", ".join(f"${name}" for name in allowed)
        raise TemplateFileError(f"{path}: unknown placeholder(s): {names}; allowed: {listed}")
    for name in required:
        if name not in found:
            reason = f" ({why[name]})" if why and name in why else ""
            raise TemplateFileError(f"{path}: ${name} is missing{reason}")
    return template.template
