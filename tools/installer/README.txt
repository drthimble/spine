Spine {version}: the local app

This folder installs Spine on your computer: the wheel
spine-{version}-py3-none-any.whl, the wheel of Thalamus {thalamus_version}
(thalamus-{thalamus_version}-py3-none-any.whl) and the scripts that install
both. Extract the zip first; the scripts need the wheels next to them.

Thalamus gives Claude Desktop and Claude Code access to your wikis and banks.
It is installed with Spine and runs when you switch it on in Spine's
settings (then a card on Spine's overview and the entry Thalamus in Spine's
sidebar open it), or by hand in a terminal with
thalamus app --include <path of Spine's spine.toml>; after that (or once the
switch has been on), thalamus app is enough.

Once, before you start, install git:
  macOS:    xcode-select --install
  Windows:  winget install Git.Git

The installer needs the network: astral.sh (uv, if it is missing), GitHub
(a Python of uv's own, whatever Python the computer has) and PyPI (the
packages). If it cannot reach them, ask about a proxy.

macOS: open the Terminal, change into this folder (type cd and a space, drag
the folder onto the window, press Return) and run
  sh install.sh
A double-click does not work: it opens the script instead of running it.
Then start Spine from ~/Applications, Launchpad or Spotlight.

Windows: double-click install.cmd. Then start Spine from the Start menu.
If Windows says it protected your PC, click More info, then Run anyway.
If a company policy refuses to run the script, ask your IT.

Update: extract the new zip and run the same script again. It updates Spine
and Thalamus; your data stay.

Uninstall, in this folder: on macOS run sh install.sh --uninstall in the
Terminal, on Windows install.cmd -Uninstall in a Command Prompt. It removes
Spine and Thalamus. uv and its Python stay. Your data stay in the instance
folders of Spine and Thalamus; delete them yourself if you no longer need them:
  macOS:    ~/Library/Application Support/spine and .../thalamus
  Windows:  %LOCALAPPDATA%\spine and %LOCALAPPDATA%\thalamus

On Windows, installing Thalamus is built but not tried yet.
