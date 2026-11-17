"""The template filters of every page: German dates and times that do not depend on the locale,
and a forge's name and what it calls a pull request. create_app registers them (FILTERS)."""
from __future__ import annotations

from datetime import date, datetime

_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember")

# A forge's name on the pages, by its key in spine.wiki.forge.FORGES.
FORGE_NAMES = {"forgejo": "Forgejo", "gitlab": "GitLab"}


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


def pr_term(forge: str | None) -> str:
    """What the forge `forge` calls a pull request: "Merge-Request" on GitLab, else
    "Pull-Request"."""
    return "Merge-Request" if forge == "gitlab" else "Pull-Request"


FILTERS = (german_date, german_time, forge_name, pr_term)
