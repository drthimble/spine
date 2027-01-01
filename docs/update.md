# Updating Dr.Thimble with one click

When a newer [Dr.Thimble](https://github.com/drthimble/drthimble) is published, the card **New
version of Dr.Thimble** at the end of [the overview](app-daily-work.md#the-overview) can update
Spine, Thalamus and Colliculus for you. **Update Dr.Thimble** opens a page that says what is new,
what will happen and what to do if it fails; **Start update** begins. No terminal is needed.

## When you get the button

- All three apps come from the same published zip of Dr.Thimble, installed by an installer of
  this or a later version. The installer keeps a copy of itself, which the way back needs. So the
  first version with this feature has to be installed by hand.
- Spine runs on your own instance folder, not on another `spine.toml` given with `--config`.
- The switch **Look for new versions of Dr.Thimble** is on
  ([Data & instance](app-settings.md#data--instance)), and GitHub names a checksum for the download.

Otherwise the card links to the download, and you run its installer yourself. A Spine installed
from PyPI, run from the source code or installed from a package built for development (`.dev`) is
not offered anything.

## What happens

The button is locked while a run is going on. **The update needs a network connection all the
time.**

1. Spine checks that git and uv (0.13 or newer) are there, that all three apps have the same
   version and that there is room for the backup. Then it downloads the zip from GitHub and compares
   its size and SHA-256 checksum. If something fails here, nothing has been changed.
2. Spine, Thalamus and Colliculus are quit, and their data are backed up. Your agents cannot reach
   them for some minutes. Without a complete backup nothing is installed.
3. The installer of the new version runs. It starts Spine.
4. The update checks that Spine answers and that all three apps have the new version. If not, the
   former version is installed again and your data are put back.

Leave the page open: it turns green when you can open Spine again, and red when the update did not
work. Thalamus and Colliculus start again with Spine when their switch is on; one you started by
hand you start again yourself. It also turns red after ten minutes
without an answer, on a slow connection perhaps: if the update is still at work, the command says
so and changes nothing, and the page turns green once it is done.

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

## If the update fails

- **It did not start**, or **the former version is back**: there is nothing to do.
- **The former version did not come back by itself**, or the update was interrupted (a power cut, a
  network that broke): run the command that the page and the overview show. With the network gone,
  wait until it is there again.

The command also stands in `RESTORE.html` in the folder of the backup, which opens in any browser,
without Spine. Run it in a terminal (Windows: a Command Prompt). It quits the three apps, puts the
data of the backup back and installs the former version. **It replaces everything that was added or
changed in the apps since the backup.** If it fails, run it again once the cause is gone. You can
also use it after an update that worked.

The last resort: install the former zip from the
[releases page](https://github.com/drthimble/drthimble/releases) by hand; your data stay as they are
then, they are not put back to the backup. Afterwards press **OK** on the overview. The log is
`logs/update.log` in the instance folder.

## Where the backup is

In Spine's instance folder, in `updates/backup-<new build>/`:

- macOS: `~/Library/Application Support/spine/`
- Windows: `%LOCALAPPDATA%\spine\`
- Linux: `~/.local/share/spine/` (or below `$XDG_DATA_HOME`)

The card **New versions** names the folder and when the backup was made. **It holds your keys**:
give it to nobody. On macOS and Linux only your account can read it.

An update that worked removes the backups before its own; uninstalling Dr.Thimble leaves them.
Against a broken disk they do not help: see [Backup and restore](backup.md). Updating by hand, with
the installer of a downloaded zip, makes **no backup**.

## Limits

- A second Spine, started with `--config`, runs on while its programs are replaced. Quit it first.
- The update does not see `spine` commands running in a terminal or a scheduled job. Let them
  end first, and change no settings while the new version is downloaded.
- Set only in your shell, `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR` or `XDG_BIN_HOME` are unknown to an
  app started from the shortcut. A proxy set only in macOS' network settings is unknown to uv,
  which needs `HTTPS_PROXY`.
- While the data are being saved or put back, Spine does not start.
- Unlock files you have locked in the Finder if they keep the data from being put back.
- Installing and updating from Spine has not been run on Windows yet.
