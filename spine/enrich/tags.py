# spine/enrich/tags.py
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from spine.config import Config, home_wiki
from spine.errtext import os_reason
from spine.messages import Message, coded_text
from spine.wiki.repo import refuse_linked

# A tag name is structure, so it is an English lowercase slug (it also becomes a Hindsight tag
# and the first segment of every topic path).
TAG_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# Where a wiki brings its own tags, relative to the top of its working copy.
WIKI_TAGS_FILE = "_meta/tags.txt"


@dataclass(frozen=True)
class TagList:
    """The closed set of tags a chat may be filed under, loaded from a text file (or merged
    from several).
    `names` keeps file order; `prompt_block` is the list (with optional per-tag hints) as the
    LLM sees it; `hints` gives, per name in `names`, its hints (`()` when none are known)."""
    names: tuple[str, ...]
    prompt_block: str
    hints: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class TagSource:
    """One list that contributes to the effective tag list: `label` is "own" for the instance's
    own list, else the name of the wiki sink it comes from."""
    label: str
    tags: TagList


@dataclass(frozen=True)
class EffectiveTags:
    """The effective tag list (own list and the wikis' lists, merged) and how reading went:
    `tags` is None exactly when `error` is set; `warnings` name the wikis left out; `sources`
    are the contributing lists in merge order. The error and the warnings are coded messages
    (the codes tags.*: spine.messages.CODES), not yet printed: a printed line carries one as
    a CodedText (spine.messages.coded), so the app gets its code."""
    tags: TagList | None
    error: Message | None
    warnings: tuple[Message, ...]
    sources: tuple[TagSource, ...]


class TagListError(ValueError):
    """Raised on a tag list whose content is invalid (not on an unreadable file)."""


def load_tags(path, *, allow_empty: bool = False) -> TagList:
    """Parse a tag list: one tag per line, optionally `name: hint`; blank lines and `#` lines
    are skipped. Raises TagListError on a name that is not a lowercase slug, a duplicate, or a
    list without tags (with `allow_empty`, that is the empty list instead). OSError and
    UnicodeDecodeError from reading the file propagate as-is."""
    entries: list[tuple[str, str | None]] = []
    for lineno, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            name, hint = line.split(":", 1)
            name, hint = name.strip(), hint.strip() or None
        else:
            name, hint = line, None
        if not TAG_SLUG.fullmatch(name):
            raise TagListError(
                f"{path}:{lineno}: tag {name!r} is not a lowercase slug (a-z, 0-9, '-')")
        if any(name == seen for seen, _ in entries):
            raise TagListError(f"{path}:{lineno}: duplicate tag {name!r}")
        entries.append((name, hint))
    if not entries and not allow_empty:
        raise TagListError(f"{path}: no tags")
    return _tag_list([(name, (hint,) if hint else ()) for name, hint in entries])


def merge_tag_lists(lists: Iterable[TagList]) -> TagList:
    """Several tag lists as one: every name once, where it first occurs; its hints from all
    lists in order, each once (compared without surrounding whitespace), joined with "; " in the
    prompt block. A list without hints (`hints` empty) contributes only its names."""
    merged: dict[str, list[str]] = {}
    for tag_list in lists:
        for name, hints in zip(tag_list.names,
                               tag_list.hints or ((),) * len(tag_list.names), strict=True):
            kept = merged.setdefault(name, [])
            for hint in hints:
                if hint.strip() not in kept:
                    kept.append(hint.strip())
    return _tag_list([(name, tuple(hints)) for name, hints in merged.items()])


def _tag_list(entries: list[tuple[str, tuple[str, ...]]]) -> TagList:
    """The TagList of (name, hints) entries in order, with its prompt block."""
    prompt_block = "\n".join(f"- {name}: {'; '.join(hints)}" if hints else f"- {name}"
                             for name, hints in entries)
    return TagList(names=tuple(name for name, _ in entries), prompt_block=prompt_block,
                   hints=tuple(hints for _, hints in entries))


def tag_list(cfg: Config | None) -> EffectiveTags:
    """The effective tag list of `cfg` (read_effective_tags): its [enrich] tag list merged
    with the _meta/tags.txt of every wiki [[sink]] in the order of spine.toml, the home wiki's
    (home_wiki) a must; EffectiveTags(None, None, (), ()) without a config or without [enrich].
    Its error is not yet printed: every sink with a tags filter reports it as its own error, the
    others still run."""
    if cfg is None or cfg.enrich is None:
        return EffectiveTags(None, None, (), ())
    home = home_wiki(cfg)
    return read_effective_tags(Path(cfg.enrich.tags),
                               [(sink.name, Path(sink.repo), sink is home)
                                for sink in cfg.sinks.values() if sink.provider == "wiki"])


def read_effective_tags(own: Path, wikis: Sequence[tuple[str, Path, bool]]) -> EffectiveTags:
    """The effective tag list: the own list (`own`, required) merged with the _meta/tags.txt
    of every wiki in `wikis` ((sink name, working copy, is the home wiki), in spine.toml order),
    each as its last run left it. Takes paths, not a Config, so the app can call it on a
    spine.toml that load_config rejects. A working copy without the file contributes nothing; a
    missing working copy is a warning (home wiki too). An own list, or a home wiki's file, that
    cannot be read or is invalid is the error; a side wiki's is a warning and the wiki is left
    out (v2-wiki-team-app-design §5.5.5: a colleague's typo must not stop every instance). A wiki's
    file that is a symbolic link (or sits in one) or lies outside its working copy counts as
    unreadable and is never opened (refuse_linked). No message is printed yet."""
    try:
        own_tags = load_tags(own)
    except (OSError, UnicodeDecodeError) as exc:
        return EffectiveTags(None, Message("tags.own.unreadable",
                                           {"file": str(own), "why": os_reason(exc)}), (), ())
    except TagListError as exc:
        return EffectiveTags(None, Message("tags.own.invalid", {"why": exc}), (), ())
    sources: list[TagSource] = [TagSource("own", own_tags)]
    warnings: list[Message] = []
    for name, repo, is_home in wikis:
        if not Path(repo).is_dir():
            warnings.append(Message("tags.sink.no_copy", {"name": name}))
            continue
        path = Path(repo) / WIKI_TAGS_FILE
        try:
            refuse_linked(Path(repo), path)      # unread: no content in any message
            tags = load_tags(path, allow_empty=True)
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as exc:
            # The home wiki's list is the error; a side wiki's is left out (a warning).
            codes, why = ("tags.sink.unreadable", "tags.side.unreadable"), os_reason(exc)
        except TagListError as exc:
            codes, why = ("tags.sink.invalid", "tags.side.invalid"), str(exc)
        else:
            if tags.names:
                sources.append(TagSource(name, tags))
            continue
        home_code, side_code = codes
        params = {"name": name, "file": WIKI_TAGS_FILE, "why": why}
        if is_home:
            return EffectiveTags(None, Message(home_code, params), tuple(warnings), ())
        warnings.append(Message(side_code, params))
    return EffectiveTags(merge_tag_lists(s.tags for s in sources), None, tuple(warnings),
                         tuple(sources))


def stale_tags(tags: Sequence[str], known: TagList | None) -> tuple[str, ...]:
    """The tags of a tags filter (`tags`) that stand in no tag list (`known`, the effective
    list), in the order of `tags`; () without a list. Such a filter is a warning, not an error:
    the sink filters as written (the old tag still takes the chats whose enrichment carries
    it), so a team that removes a tag from its list stops no member's sink."""
    if known is None:
        return ()
    return tuple(tag for tag in tags if tag not in known.names)


def stale_tags_warning(name: str, stale: Sequence[str]) -> str:
    """The warning (not yet printed) for the sink `name` whose tags filter names the tags
    `stale` (stale_tags), holding its code (tags.sink.stale_tags)."""
    return coded_text(Message("tags.sink.stale_tags", {"name": name, "tags": ", ".join(stale)}))
