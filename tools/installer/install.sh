#!/bin/sh
# Installs, updates or uninstalls Spine on macOS (and, without a shortcut, on Linux) from the
# unpacked zip: the wheel next to this script goes into its own environment with uv, and a small
# ~/Applications/Spine.app starts the app. Run it in the Terminal: sh install.sh
set -eu

me="install.sh"
uv_installer="https://astral.sh/uv/install.sh"
app_bundle="$HOME/Applications/Spine.app"

usage() {
    cat <<EOF
usage: sh install.sh [--uninstall | --help]

Without an argument, installs Spine from the wheel next to this script, or updates it: quits a
running Spine, installs the wheel with uv (fetching uv first if it is missing), makes the
shortcut ~/Applications/Spine.app (macOS) and starts the app once.

  --uninstall  quits Spine and removes it and its shortcut; the instance folder with your data
               and uv itself stay
  --help       shows this text
EOF
}

say() {
    printf '%s: %s\n' "$me" "$*"
}

die() {
    printf '%s: %s\n' "$me" "$*" >&2
    exit 1
}

is_darwin() {
    [ "$(uname -s)" = Darwin ]
}

instance_dir() {
    if is_darwin; then
        printf '%s\n' "$HOME/Library/Application Support/spine"
    else
        printf '%s\n' "${XDG_DATA_HOME:-$HOME/.local/share}/spine"
    fi
}

# Sets wheel (absolute path) and version: exactly one spine wheel must lie next to this script,
# so that an update never installs a stale one by accident.
find_wheel() {
    # CDPATH= keeps cd from searching CDPATH for a relative folder (and printing where it went).
    here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
    count=0
    for candidate in "$here"/spine-*-py3-none-any.whl; do
        [ -e "$candidate" ] || continue
        count=$((count + 1))
        wheel=$candidate
    done
    [ "$count" -eq 1 ] ||
        die "found $count wheels (spine-*-py3-none-any.whl) in $here, expected exactly one"
    version=${wheel##*/}
    version=${version#spine-}
    version=${version%-py3-none-any.whl}
}

# On macOS /usr/bin/git is a placeholder until the Command Line Tools are installed: running it
# opens a dialog instead. It counts only when xcode-select knows a developer folder.
need_git() {
    git_path=$(command -v git) || git_path=""
    if [ -n "$git_path" ] && is_darwin && [ "$git_path" = /usr/bin/git ]; then
        xcode-select -p >/dev/null 2>&1 || git_path=""
    fi
    if [ -z "$git_path" ]; then
        printf '%s: git is missing. Install it with: xcode-select --install\n' "$me" >&2
        printf '%s: then run this script again.\n' "$me" >&2
        exit 1
    fi
}

# Sets uv to the uv where its official installer puts it, as install.ps1 looks for it:
# $UV_INSTALL_DIR (or its bin), else $XDG_BIN_HOME, else $XDG_DATA_HOME/../bin, else
# ~/.local/bin; older installers used ~/.cargo/bin. Only set variables count. Sets it empty when
# there is none.
find_installed_uv() {
    for dir in ${UV_INSTALL_DIR:+"$UV_INSTALL_DIR" "$UV_INSTALL_DIR/bin"} \
        ${XDG_BIN_HOME:+"$XDG_BIN_HOME"} ${XDG_DATA_HOME:+"$XDG_DATA_HOME/../bin"} \
        "$HOME/.local/bin" "$HOME/.cargo/bin"; do
        if [ -x "$dir/uv" ]; then
            uv="$dir/uv"
            return 0
        fi
    done
    uv=""
}

# Sets uv to the uv on PATH or, failing that, the one find_installed_uv finds; sets it empty
# when there is none.
find_uv() {
    uv=$(command -v uv) || uv=""
    [ -n "$uv" ] || find_installed_uv
}

# Like find_uv, but fetches uv with its official installer when there is none. That installer
# adds its folder to the shell profiles, for later terminals, not to this process: hence the
# lookup in its folders afterwards.
need_uv() {
    find_uv
    [ -n "$uv" ] && return 0
    say "uv is missing; fetching it with its official installer ($uv_installer)"
    # A failed download or install shows in the check below, with a clearer message.
    curl -LsSf "$uv_installer" | sh || true
    find_installed_uv
    [ -n "$uv" ] ||
        die "uv could not be installed. Check the network or ask about a proxy, then run this script again."
}

# Stops a running Spine before anything changes: an update must not swap the files of a running
# app, and a Spine that does not stop leaves everything as it was. rc 2 is spine-app's own
# answer (it did not stop, or the instance could not be read); any other rc means spine-app
# itself did not run, e.g. an installation whose environment is broken.
quit_app() {
    [ -x "$bin/spine-app" ] || return 0
    quit_rc=0
    "$bin/spine-app" --quit || quit_rc=$?
    case $quit_rc in
        0) ;;
        2) die "Spine did not stop, or its instance folder could not be read (spine-app --quit: rc 2); quit it with Beenden and run this script again" ;;
        *) die "could not run spine-app --quit (rc $quit_rc). If Spine is not running, remove the broken installation with \"$uv\" tool uninstall spine and run this script again" ;;
    esac
}

# The bundle's program names $bin in double quotes: a folder that holds a quote, $, ` or \
# would break it. The bundle's icon, spine.icns, lies next to this script (find_wheel sets here).
# Both are checked before anything changes.
check_bundle() {
    case "$bin" in
        *[\"\$\`\\]*) die "cannot make the shortcut: the folder $bin holds a quote, \$, \` or \\" ;;
    esac
    [ -f "$here/spine.icns" ] ||
        die "cannot make the shortcut: spine.icns is missing in $here (extract the whole zip)"
}

install_app() {
    say "installing Spine $version with uv"
    # --force also takes a rebuilt wheel of the version that is already installed. uv uses a
    # Python of its own (only-managed, fetched from GitHub once): otherwise it would take
    # whatever Python it finds first, on a fresh Mac /usr/bin/python3 3.9, which the wheel's
    # requires-python refuses. The variable applies to this one call, not to the app.
    # Everyone gets the one minor version the suite is tested on (uv takes its newest patch):
    # requires-python is only a floor, and a range would let uv pick the newest Python on a
    # fresh machine, for which a dependency may have no wheel yet.
    UV_PYTHON_PREFERENCE=only-managed "$uv" tool install --force --python '3.14' "${wheel}[app]" ||
        die "uv could not install $wheel"
}

# The program of the bundle starts spine-app in the background and ends at once. Were the server
# itself the bundle's program, LaunchServices would hand a second double-click to the running
# bundle, and a closed tab could not be opened again. LSUIElement keeps a short-lived Dock icon
# away. A program that is a script names no architecture: without LSArchitecturePriority, a Mac
# with Apple Silicon and no Rosetta may ask to install Rosetta first. The bundle is made here, so
# it carries no quarantine flag. Its icon is Contents/Resources/spine.icns (CFBundleIconFile).
make_bundle() {
    rm -rf "$app_bundle"
    mkdir -p "$app_bundle/Contents/MacOS" "$app_bundle/Contents/Resources"
    cp "$here/spine.icns" "$app_bundle/Contents/Resources/spine.icns" ||
        die "could not copy spine.icns into $app_bundle"
    cat >"$app_bundle/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>Spine</string>
    <key>CFBundleIdentifier</key>
    <string>local.spine.app</string>
    <key>CFBundleName</key>
    <string>Spine</string>
    <key>CFBundleDisplayName</key>
    <string>Spine</string>
    <key>CFBundleIconFile</key>
    <string>spine</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$version</string>
    <key>CFBundleVersion</key>
    <string>$version</string>
    <key>LSUIElement</key>
    <true/>
    <key>LSArchitecturePriority</key>
    <array>
        <string>arm64</string>
        <string>x86_64</string>
    </array>
</dict>
</plist>
EOF
    cat >"$app_bundle/Contents/MacOS/Spine" <<EOF
#!/bin/sh
# Made by install.sh. Starts Spine in the background and ends at once, so that every
# double-click reaches spine-app (which opens the running app's tab or starts the app).
"$bin/spine-app" </dev/null >/dev/null 2>&1 &
EOF
    chmod 755 "$app_bundle/Contents/MacOS/Spine"
}

# On macOS through the shortcut, with open: the first start is then a LaunchServices start like
# every later one, not a child of the Terminal (closing its window would offer to end the app,
# and the Terminal's environment would hide what a start from the shortcut lacks, e.g. PATH).
# HOME is passed on, so that a run with another HOME never starts the instance of the real one.
# Where open fails (open --env needs macOS 13), the bundle's program runs directly.
start_app() {
    say "starting Spine"
    if is_darwin; then
        open --env HOME="$HOME" "$app_bundle" || {
            say "open could not start $app_bundle; starting its program directly"
            "$app_bundle/Contents/MacOS/Spine"
        }
    else
        "$bin/spine-app" </dev/null >/dev/null 2>&1 &
    fi
}

run_install() {
    find_wheel
    need_git
    need_uv
    bin=$("$uv" tool dir --bin) || die "uv tool dir --bin failed"
    if is_darwin; then
        check_bundle
    fi
    quit_app
    install_app
    if is_darwin; then
        make_bundle
    fi
    start_app
    say "Spine $version is installed: the commands spine and spine-app are in $bin"
    if is_darwin; then
        say "shortcut: $app_bundle (start Spine from there, Launchpad or Spotlight)"
    else
        say "no shortcut on this system: start it with spine-app"
    fi
    say "your data stay in the instance folder $(instance_dir)"
    case ":$PATH:" in
        *":$bin:"*) ;;
        *) say "$bin is not on your PATH: to use spine and spine-app in the Terminal, run \"$uv\" tool update-shell and open a new Terminal window" ;;
    esac
}

# Never installs uv: without uv there is no uv environment to remove.
run_uninstall() {
    find_uv
    if [ -n "$uv" ]; then
        bin=$("$uv" tool dir --bin) || die "uv tool dir --bin failed"
        quit_app
        tools=$("$uv" tool list) || die "uv tool list failed"
        if printf '%s\n' "$tools" | grep -q '^spine '; then
            "$uv" tool uninstall spine || die "uv could not uninstall spine"
            say "removed Spine"
        fi
    fi
    if [ -e "$app_bundle" ]; then
        rm -rf "$app_bundle"
        say "removed the shortcut $app_bundle"
    fi
    say "the instance folder $(instance_dir) stays; delete it yourself if you no longer need your data"
}

case $# in
    0) run_install ;;
    1)
        case $1 in
            --uninstall) run_uninstall ;;
            --help | -h) usage ;;
            *) printf '%s: unknown argument: %s\n' "$me" "$1" >&2; usage >&2; exit 2 ;;
        esac
        ;;
    *) printf '%s: expected at most one argument, got: %s\n' "$me" "$*" >&2; usage >&2; exit 2 ;;
esac
