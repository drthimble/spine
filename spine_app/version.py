"""Spine's version, as the card Instance shows it: read from Spine's installed metadata and split
at the `+` (a local version, PEP 440) into Spine's release and the build number of the
Dr.Thimble package that stamped it into the wheel. Run from the source code (`uv run` in the
checkout) the version has no build number. No Flask here."""
# Counterpart: Thalamus' split_version in src/thalamus/__init__.py.
# The same pattern, adapted to each side: a change to what both share goes to both.
from __future__ import annotations

from importlib import metadata


def split_version(version: str) -> tuple[str, str | None]:
    """The release and the build number of `version` (`2.0.0rc1+26k26p07`); the build number is
    None without a `+`."""
    release, _, build = version.partition("+")
    return release, build or None


# The name Spine is installed under: its pyproject.toml's name, which differs from the import
# name spine, as PyPI has a different project called spine.
DISTRIBUTION = "drthimble-spine"


def installed_version() -> str | None:
    """The version of the installed distribution `drthimble-spine`; None when it has no metadata."""
    try:
        return metadata.version(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return None
