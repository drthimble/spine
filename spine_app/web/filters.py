"""The template filters of every page, in the request's language: dates and times whose names and
patterns come from the catalog (format.*), never from the system's locale, the names of a
source's format, a source's title, a sink's provider and a forge, and what a forge calls a pull
request. A page shows these names, never the keys of spine.toml. create_app registers them
(FILTERS)."""
from __future__ import annotations

import functools
from collections.abc import Callable
from datetime import date, datetime

from jinja2 import pass_context

from spine.wiki.forges import FORGES
from spine_app.i18n import Catalog, catalog
from spine_app.queries.settings import FORMAT_NAMES
from spine_app.web.language import current_language, t

# A sink's provider on the pages, by its key in [sinks.<name>] provider.
PROVIDER_NAMES = {"wiki": "Wiki", "hindsight": "Hindsight", "radar": "Radar", "facts": "Facts"}


def _texts(lang: str | None) -> Catalog:
    # The dates read the catalog directly, on purpose: language.t has no list. A missing date
    # key is therefore not softened to a fallback; the catalog tests guarantee the keys.
    return catalog(lang or current_language())


def long_date(day: date, lang: str | None = None) -> str:
    """The day with its weekday, "Saturday, November 14" (format.long_date), in `lang`, by
    default the request's."""
    texts = _texts(lang)
    return texts.t("format.long_date", weekday=texts.list("format.weekdays")[day.weekday()],
                   day=day.day, month=texts.list("format.months")[day.month - 1])


def local_time(timestamp: str, lang: str | None = None) -> str:
    """An ISO timestamp of the core (UTC) in local time, "14 November 2026, 09:41"
    (format.time), in `lang`, by default the request's; a value that is no ISO timestamp as it
    is."""
    try:
        moment = datetime.fromisoformat(timestamp).astimezone()
    except ValueError:
        return timestamp
    texts = _texts(lang)
    month = texts.list("format.months")[moment.month - 1]
    return texts.t("format.time", day=moment.day, month=month, year=moment.year,
                   hhmm=f"{moment:%H:%M}")


def forge_name(forge: str) -> str:
    """The name of the forge `forge` (its key in [wikis.<name>] forge): its class's NAME; a key
    the core does not know shows as it is."""
    return FORGES[forge].NAME if forge in FORGES else forge


def format_name(fmt: str) -> str:
    """The name of the source format `fmt` (a [[sources]] format, a chat's source): its proper
    name in FORMAT_NAMES, else the request's text format.names.<fmt>; a format the core does not
    know as it is."""
    if fmt not in FORMAT_NAMES:
        return fmt
    return FORMAT_NAMES[fmt] or t(f"format.names.{fmt}")


def source_label(source) -> str:
    """The title of a source (a SourceForm, a SourceInfo: its `name` and `format`): the format's
    name (format_name) while its name is the format's, the name it has without one; else its
    name with the format's behind it, "home · OpenWebUI". "" for an entry without a format."""
    shown = format_name(source.format)
    if not source.name or source.name == source.format:
        return shown
    return f"{source.name} · {shown}"


def provider_name(provider: str) -> str:
    """The name of the sink provider `provider`: PROVIDER_NAMES, else as it is."""
    return PROVIDER_NAMES.get(provider, provider)


def pr_term(forge: str | None) -> str:
    """What the forge `forge` calls a pull request (its class's PULL_TERM: a merge request on
    GitLab); a pull request without a forge or for one the core does not know."""
    if forge in FORGES and FORGES[forge].PULL_TERM == "merge_request":
        return t("format.merge_request")
    return t("format.pull_request")


def _per_request(func: Callable[..., str]) -> Callable[..., str]:
    """`func` as a template filter that Jinja never works out ahead: it folds a filter of a
    literal (`"claude-chat"|format_name`) once, when it compiles the template, and the text would
    keep the language of the request that compiled it. A filter that takes the context is never
    folded; this one passes it by."""
    @functools.wraps(func)
    @pass_context
    def per_request(_context, *args, **kwargs) -> str:
        return func(*args, **kwargs)
    return per_request


# Those whose text depends on the request's language go through _per_request.
FILTERS = (*map(_per_request, (long_date, local_time, format_name, source_label, pr_term)),
           provider_name, forge_name)
