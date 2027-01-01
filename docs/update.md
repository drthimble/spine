# Updating Dr.Thimble with one click

When a newer [Dr.Thimble](https://github.com/drthimble/drthimble) is published, the card **New
version of Dr.Thimble** at the end of [the overview](app-daily-work.md#the-overview) can update
Spine, Thalamus and Colliculus for you: press **Update Dr.Thimble**. No terminal is needed.

## When you get the button

- All three apps come from the same published zip of Dr.Thimble, installed by an installer of
  this or a later version. The installer keeps a copy of itself, which the way back needs. So the
  first version with this feature has to be installed by hand.
- Spine runs on your own instance folder, not on another `spine.toml` given with `--config`.
- The switch **Look for new versions of Dr.Thimble** is on
  ([Data & instance](app-settings.md#data--instance)).
- GitHub names a checksum for the download, and no earlier update is still waiting to be mended.

Otherwise the card links to the download, and you run its installer yourself. A Spine installed
from PyPI, run from the source code or installed from a package built for development (`.dev`) is
not offered anything. If only Thalamus or Colliculus was replaced by hand, the update ends before
it changes anything and says so.

## What the button does

The button is locked while a run is going on.

1. Spine asks the three apps what has to be saved, checks that there is room for it, downloads
   the zip from GitHub, compares its size and SHA-256 checksum, and unpacks it. The apps still
   run. If something fails here, nothing has been changed.
2. Spine, Thalamus and Colliculus are quit. Your agents cannot reach them for some minutes.
3. Their data are backed up. Without a complete backup nothing is installed.
4. The installer of the new version runs. It starts Spine.
5. The update checks that Spine answers and that all three apps have the new version.

Leave the page open; Spine opens again by itself, maybe in a new tab. The overview then says how
it ended. Thalamus and Colliculus start again with Spine when their switch is on; one you started
by hand you start again yourself.

## What is backed up

| App | Saved |
|---|---|
| Spine | the database, the folders `secrets/` and `wikis/`, the home wiki also elsewhere, `spine.toml`, the files it names as settings, `tags.txt` |
| Thalamus | the database, `thalamus.toml`, `secrets/` |
| Colliculus | the database, `colliculus.toml`, `secrets/`, `taste/` |

The backup also holds the installer of the former version.

Not saved, because the update does not change it and it is large, temporary or can be made again:
raw files you imported or archived (`archive/`, `knowledge/`), logs, Thalamus' `data/` (copies,
search index, call log). What lies outside this computer, such as your Hindsight banks or what
was pushed to a forge, is not part of it either.

The settings files count when they lie in the folder of `spine.toml` or below it, or in a wiki.
A side wiki outside `wikis/` is not saved, apart from such settings files in it. Key files outside
`secrets/` are not saved.

## Where the backup is

In Spine's instance folder, in `updates/backup/`:

- macOS: `~/Library/Application Support/spine/`
- Windows: `%LOCALAPPDATA%\spine\`
- Linux: `~/.local/share/spine/` (or below `$XDG_DATA_HOME`)

The card **New versions** names the folder and when the backup was made. **It holds your keys**:
give it to nobody. On macOS and Linux only your account can read it.

One backup is kept. The next update that works replaces it. Uninstalling Dr.Thimble leaves it.

It helps against an update that goes wrong, not against a broken disk: it lies on the same disk as
your data. For that, see [Backup and restore](backup.md).

## When an update does not work

- **It did not start.** Nothing was changed.
- **The installer fails, or the new version does not run.** The former version is installed
  again and your data are put back. The overview says **The update did not work.**
- **Bringing it back fails too, or the update was interrupted** (a power cut, say). The overview
  shows a command, and no new update starts until it is mended. The backup is then in
  `updates/backup-new/`.

The log is `logs/update.log` in the instance folder.

## Going back by hand

Each backup has a file `RESTORE.txt` with one command. Run it in a terminal (Windows: a Command
Prompt). It quits the three apps, puts the data of the backup back and installs the former
version. **It replaces everything that was added or changed in the apps since the backup.** You can
also use it after an update that worked.

Updating by hand, with the installer of a downloaded zip, makes **no backup**.

## Limits

- A second Spine, started with `--config`, runs on while its programs are replaced. Quit it first.
- The update does not see `spine` commands running in a terminal or a scheduled job. Let them
  end first.
- Set only in your shell, `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR` or `XDG_BIN_HOME` are unknown to an
  app started from the shortcut. A proxy set only in macOS' network settings is unknown to uv,
  which needs `HTTPS_PROXY`. In both cases the update fails and the former version comes back.
- While the data are being saved or put back, Spine does not start.
- If you ended the process of the update yourself, the installer it started may still run. Wait
  for it to end before you run the restore command.
- Installing and updating from Spine has not been run on Windows yet.
