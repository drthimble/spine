"""The template filters of every page: German dates and times that do not depend on the locale,
the names of a source's format, a sink's provider and a forge, and what a forge calls a pull
request. A page shows these names, never the keys of spine.toml. create_app registers them
(FILTERS)."""
from __future__ import annotations

from datetime import date, datetime

from spine_app.queries.settings import FORMAT_NAMES

_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember")

# A forge's name on the pages, by its key in spine.wiki.forge.FORGES.
FORGE_NAMES = {"forgejo": "Forgejo", "gitlab": "GitLab"}
# A sink's provider on the pages, by its key in [[sink]] provider.
PROVIDER_NAMES = {"wiki": "Wiki", "hindsight": "Hindsight", "radar": "Radar"}


def german_date(day: date) -> str:
    """"Samstag, 14. November": the weekday and month names do not depend on the locale."""
    return f"{_WEEKDAYS[day.weekday()]}, {day.day}. {_MONTHS[day.month - 1]}"


def german_time(timestamp: str) -> str:
    """An ISO timestamp of the core (UTC) in local time, "14. November 2026, 09:41"; a value
    that is no ISO timestamp as it is."""
    try:
        moment = datetime.fromisoformat(timestamp).astimezone()
    except ValueError:
        return timestamp
    return f"{moment.day}. {_MONTHS[moment.month - 1]} {moment.year}, {moment:%H:%M}"


def forge_name(forge: str) -> str:
    """The name of the forge `forge` (its key in [[sink]] forge); a key without a name in
    FORGE_NAMES shows as it is."""
    return FORGE_NAMES.get(forge, forge)


def format_name(fmt: str) -> str:
    """The name of the source format `fmt` (a [[knowledge]] format, a chat's source):
    FORMAT_NAMES, else as it is."""
    return FORMAT_NAMES.get(fmt, fmt)


def provider_name(provider: str) -> str:
    """The name of the sink provider `provider`: PROVIDER_NAMES, else as it is."""
    return PROVIDER_NAMES.get(provider, provider)


def pr_term(forge: str | None) -> str:
    """What the forge `forge` calls a pull request: "Merge-Request" on GitLab, else
    "Pull-Request"."""
    return "Merge-Request" if forge == "gitlab" else "Pull-Request"


FILTERS = (german_date, german_time, format_name, provider_name, forge_name, pr_term)
