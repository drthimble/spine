"""spine_app.version: Spine's version from its installed metadata, split at the `+` into the
release and the build number of the Dr.Thimble package (none when Spine runs from its source
code), and None when no metadata is there."""
from importlib import metadata

from spine_app.version import DISTRIBUTION, installed_version, split_version


def test_split_version_with_a_build():
    assert split_version("2.0.0rc1+26k26p07") == ("2.0.0rc1", "26k26p07")


def test_split_version_without_a_build():
    assert split_version("2.0.0rc1") == ("2.0.0rc1", None)


def test_installed_version_reads_the_metadata_of_spine(monkeypatch):
    asked = []

    def version(name):
        asked.append(name)
        return "2.0.0rc1+26k26p07"

    monkeypatch.setattr(metadata, "version", version)
    assert installed_version() == "2.0.0rc1+26k26p07"
    assert asked == [DISTRIBUTION]


def test_installed_version_is_none_without_metadata(monkeypatch):
    def version(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "version", version)
    assert installed_version() is None
