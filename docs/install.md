# Installing

Spine has two commands, and every way of installing it brings both:

- **`spine`**, the command line. It is the core: ingest, enrich, sync, check, backup. It needs
  Python 3.14 or later and no other package; a wiki also needs git.
- **`spine-app`**, the local app in your browser ([app.md](app.md)). It needs the extra `app`
  (Flask, waitress, tomlkit). It sets up `spine.toml` through forms and runs the `spine` commands
  itself, so the app and the command line work on the same `spine.toml` and database.

## The easy way: Dr.Thimble

Most users install Spine with [Dr.Thimble](https://github.com/drthimble/drthimble), a
zip that installs Spine, [Thalamus](https://github.com/drthimble/thalamus) and
[Colliculus](https://github.com/drthimble/colliculus) together on macOS and Windows (and on Linux, without a shortcut). Its installer fetches uv and
a Python 3.14 of uv's own, installs each program with exactly the package versions its zip
names, makes the shortcut **Dr.Thimble** and starts Spine. From then on the shortcut starts the
app. The commands `spine`, `spine-app`, `thal` and `colli` land in uv's folder for tools. Dr.Thimble's
README says how to install, update and uninstall. Spine can then
[update all three with one click](update.md).

The app keeps its data in its instance folder (macOS `~/Library/Application Support/spine`,
Windows `%LOCALAPPDATA%\spine`); an update or an uninstall leaves it alone. See
[Starting](app.md#starting) for the instance folder.

## From PyPI, with uv

```bash
uv tool install "drthimble-spine[app]"   # the command line and the app; without [app] only spine
```

The package is called `drthimble-spine`, as PyPI's `spine` is a different project; the commands are
`spine` and `spine-app`. uv takes the newest versions of the packages Spine needs, Dr.Thimble the
ones it was tested with.

## From source, with uv

For development, or to run Spine from a checkout:

```bash
git clone https://github.com/drthimble/spine.git
cd spine
uv sync --locked --extra app          # exactly the versions in uv.lock, the app included
uv run spine --help                   # the command line
uv run --extra app spine-app          # the app, with the instance in your user folder
uv run --extra app spine-app --config spine.toml   # or the instance of this spine.toml
```

[uv](https://docs.astral.sh/uv/) fetches a Python 3.14 when the machine has none. `uv.lock` is
committed: `--locked` installs exactly its versions and stops when it no longer fits
`pyproject.toml` instead of changing it. Dr.Thimble builds its zips from the same lock. To
update the dependencies, run `uv lock --upgrade`, run the tests and commit `uv.lock`.

`python -m spine_app` is the same as `spine-app`. Without the extra `app` the app stops with
`spine-app needs the app extra: pip install 'drthimble-spine[app]'` (rc 2); the command line runs without it.

**The tests:**

```bash
uv run --extra app pytest -q -n auto
```

Without `--extra app` the app's tests are skipped. pytest comes with the `dev` group of
`pyproject.toml`, at the version in `uv.lock`; `-n auto` spreads the tests over the processors.

**Without uv**, `pip install '.[app]'` in a Python 3.14 environment installs both commands. pip
does not read `uv.lock`: it takes the newest versions `pyproject.toml` allows.

## Thalamus and Colliculus

Spine's app can start Thalamus and Colliculus and link to them (the overview's card **Companion
apps**, see [Data & instance](app-settings.md#data--instance)). It finds the commands `thal`
and `colli` next to its own program, where Dr.Thimble puts them, or on `PATH`; without one the app
says that it is not installed. To run Thalamus from source, or alone in a container, see
[its README](https://github.com/drthimble/thalamus); Colliculus from source,
[its README](https://github.com/drthimble/colliculus).
