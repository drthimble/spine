# tests/test_installer_sh.py
"""tools/installer/install.sh against stubs: uv, git, curl, open, spine-app and thalamus are small sh
scripts that append their call to $HOME/calls.log. HOME is a tmp folder, PATH holds the stubs and the
system folders only, and the environment is otherwise empty, so no run touches the real profile
(the open stub keeps LaunchServices out of it)."""
import re
import shutil
import stat
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "installer" / "install.sh"
ICNS = ROOT / "tools" / "installer" / "spine.icns"
WHEEL = "spine-0.1.0-py3-none-any.whl"
THALAMUS_WHEEL = "thalamus-0.1.0-py3-none-any.whl"
REQUIRES_PYTHON = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"]["requires-python"]
# The installer pins the minor version that is the floor of requires-python (the tested one).
INSTALLER_PYTHON = REQUIRES_PYTHON.removeprefix(">=")
darwin_only = pytest.mark.skipif(sys.platform != "darwin", reason="the shortcut is macOS-only")


def _write_stub(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


@dataclass
class Kit:
    home: Path          # HOME, with a space in its name
    zipdir: Path        # the unpacked zip: install.sh and the wheel, with a space in its name
    stubs: Path         # first on PATH
    templates: Path     # stubs that uv and curl install, not on PATH

    @property
    def bin(self) -> Path:
        return self.home / ".local" / "bin"

    @property
    def wheel(self) -> Path:
        return self.zipdir / WHEEL

    @property
    def bundle(self) -> Path:
        return self.home / "Applications" / "Spine.app"

    @property
    def install_call(self) -> str:
        return f"uv tool install --force --python {INSTALLER_PYTHON} {self.wheel}[app]"

    @property
    def thalamus_install_call(self) -> str:
        return f"uv tool install --force --python {INSTALLER_PYTHON} {self.zipdir / THALAMUS_WHEEL}"

    def run(self, *args: str, env: dict[str, str] | None = None, cwd: Path | None = None,
            script: str | None = None) -> subprocess.CompletedProcess:
        """install.sh with `args`; `env` adds to the minimal environment, `script` is the path
        sh gets (default: the absolute one), `cwd` its working folder."""
        full_env = {"HOME": str(self.home), "PATH": f"{self.stubs}:/usr/bin:/bin", **(env or {})}
        return subprocess.run(["/bin/sh", script or str(self.zipdir / "install.sh"), *args],
                              env=full_env, cwd=cwd, capture_output=True, text=True, timeout=60)

    def calls(self) -> list[str]:
        log = self.home / "calls.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def forget_calls(self) -> None:
        (self.home / "calls.log").unlink(missing_ok=True)

    def wait_for_start(self) -> list[str]:
        """The calls once the background start has logged `spine-app` (up to 5 s)."""
        deadline = time.monotonic() + 5
        while "spine-app" not in self.calls() and time.monotonic() < deadline:
            time.sleep(0.05)
        calls = self.calls()
        assert "spine-app" in calls, calls
        return calls

    def without_uv(self) -> None:
        (self.stubs / "uv").unlink()


@pytest.fixture
def kit(tmp_path) -> Kit:
    home = tmp_path / "home dir"
    zipdir = tmp_path / "spine app 0.1.0"
    stubs = tmp_path / "stubs"
    templates = tmp_path / "templates"
    for folder in (home, zipdir, stubs, templates):
        folder.mkdir()
    shutil.copy(SCRIPT, zipdir / "install.sh")
    shutil.copy(ICNS, zipdir / "spine.icns")
    (zipdir / WHEEL).write_bytes(b"")
    (zipdir / THALAMUS_WHEEL).write_bytes(b"")

    _write_stub(templates / "spine-app", """\
printf '%s\\n' "spine-app${*:+ $*}" >> "$HOME/calls.log"
if [ -f "$HOME/quit_rc" ]; then exit "$(cat "$HOME/quit_rc")"; fi
""")
    _write_stub(templates / "thalamus", """\
printf '%s\\n' "thalamus${*:+ $*}" >> "$HOME/calls.log"
if [ -f "$HOME/thalamus_quit_rc" ]; then exit "$(cat "$HOME/thalamus_quit_rc")"; fi
""")
    _write_stub(templates / "uv", f"""\
printf '%s\\n' "uv $*" >> "$HOME/calls.log"
bin="$HOME/.local/bin"
case "$*" in
  "tool dir --bin")
    if [ -f "$HOME/bin_dir" ]; then cat "$HOME/bin_dir"; else printf '%s\\n' "$bin"; fi ;;
  "tool install --force --python "*/thalamus-*-py3-none-any.whl)
    printf '%s\\n' "uv python preference: ${{UV_PYTHON_PREFERENCE-unset}}" >> "$HOME/calls.log"
    mkdir -p "$bin"
    cp '{templates}/thalamus' "$bin/thalamus" ;;
  "tool install --force --python "*)
    printf '%s\\n' "uv python preference: ${{UV_PYTHON_PREFERENCE-unset}}" >> "$HOME/calls.log"
    mkdir -p "$bin"
    cp '{templates}/spine-app' "$bin/spine-app" ;;
  "tool list")
    if [ -f "$HOME/list_rc" ]; then exit "$(cat "$HOME/list_rc")"; fi
    if [ -e "$bin/spine-app" ]; then printf 'spine v0.1.0\\n- spine\\n- spine-app\\n'; fi
    if [ -e "$bin/thalamus" ]; then printf 'thalamus v0.1.0\\n- thalamus\\n'; fi ;;
  "tool uninstall spine") rm -f "$bin/spine-app" ;;
  "tool uninstall thalamus") rm -f "$bin/thalamus" ;;
  *) echo "uv stub: unexpected call: $*" >&2; exit 99 ;;
esac
""")
    shutil.copy(templates / "uv", stubs / "uv")
    _write_stub(stubs / "git", 'printf \'%s\\n\' "git $*" >> "$HOME/calls.log"\n')
    # Prints a script that does what the official installer does to the stub world: uv in
    # $XDG_BIN_HOME, or in ~/.local/bin without it.
    _write_stub(stubs / "curl", f"""\
printf '%s\\n' "curl $*" >> "$HOME/calls.log"
cat <<'EOS'
dir="${{XDG_BIN_HOME:-$HOME/.local/bin}}"
mkdir -p "$dir"
cp '{templates}/uv' "$dir/uv"
EOS
""")
    # open --env HOME=<home> <bundle>: logs the call and runs the bundle's program, as
    # LaunchServices would; the real open would register the tmp bundle in the user's session.
    _write_stub(stubs / "open", """\
printf '%s\\n' "open $*" >> "$HOME/calls.log"
for last in "$@"; do :; done
exec "$last/Contents/MacOS/Spine"
""")
    return Kit(home=home, zipdir=zipdir, stubs=stubs, templates=templates)


def test_install_runs_the_steps_in_order(kit):
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    install = kit.install_call
    assert install in calls
    assert calls.index(install) < calls.index("spine-app")
    # A Python of uv's own, whatever Python the machine has (a fresh Mac: /usr/bin/python3 3.9).
    assert calls[calls.index(install) + 1] == "uv python preference: only-managed"
    # There was no spine-app yet, so nothing to quit.
    assert "spine-app --quit" not in calls
    assert str(kit.bin) in out.stdout


def test_the_python_uv_installs_with_is_the_projects():
    # One exact minor version, quoted, and it is the floor of pyproject.toml's requires-python:
    # a range would let uv pick a newer Python than the suite is tested on. Thalamus gets the
    # same one.
    text = SCRIPT.read_text(encoding="utf-8")
    spine, thalamus = re.findall(r"--python '([^']*)'", text)
    assert re.fullmatch(r"3\.\d+", spine), spine
    assert REQUIRES_PYTHON == ">=" + spine
    assert thalamus == spine
    assert text.count("UV_PYTHON_PREFERENCE=only-managed ") == 2


def test_install_installs_thalamus_after_spine(kit):
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    spine, thalamus = kit.install_call, kit.thalamus_install_call
    assert calls.index(spine) < calls.index(thalamus) < calls.index("spine-app")
    assert calls[calls.index(thalamus) + 1] == "uv python preference: only-managed"
    assert (kit.bin / "thalamus").exists()
    # There was no thalamus yet, so nothing to quit; and it is never started.
    assert not any(c.startswith("thalamus") for c in calls), calls


@darwin_only
def test_install_makes_an_app_bundle(kit):
    out = kit.run()
    assert out.returncode == 0, out.stderr
    kit.wait_for_start()
    plist = kit.bundle / "Contents" / "Info.plist"
    lint = subprocess.run(["/usr/bin/plutil", "-lint", str(plist)], capture_output=True,
                          text=True)
    assert lint.returncode == 0, lint.stdout + lint.stderr

    def key(name: str) -> str:
        return subprocess.run(["/usr/bin/plutil", "-extract", name, "raw", "-o", "-", str(plist)],
                              capture_output=True, text=True, check=True).stdout.strip()

    assert key("CFBundleExecutable") == "Spine"
    assert key("CFBundleIdentifier") == "local.spine.app"
    assert key("CFBundleShortVersionString") == "0.1.0"
    assert key("CFBundleVersion") == "0.1.0"
    assert key("LSUIElement") == "true"
    assert key("CFBundleIconFile") == "spine"
    icon = kit.bundle / "Contents" / "Resources" / "spine.icns"
    assert icon.read_bytes() == ICNS.read_bytes()
    architectures = subprocess.run(["/usr/bin/plutil", "-extract", "LSArchitecturePriority",
                                    "json", "-o", "-", str(plist)], capture_output=True,
                                   text=True, check=True).stdout.strip()
    assert architectures == '["arm64","x86_64"]'
    program = kit.bundle / "Contents" / "MacOS" / "Spine"
    assert program.stat().st_mode & stat.S_IXUSR
    # Detached from the bundle's program, which ends at once.
    assert (f'"{kit.bin}/spine-app" </dev/null >/dev/null 2>&1 &\n'
            in program.read_text(encoding="utf-8"))
    assert str(kit.bundle) in out.stdout


@darwin_only
def test_first_start_goes_through_launch_services(kit):
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    opened = f"open --env HOME={kit.home} {kit.bundle}"
    assert calls.index(kit.install_call) < calls.index(opened) < calls.index("spine-app")


@darwin_only
def test_first_start_runs_the_program_when_open_fails(kit):
    # open --env needs macOS 13.
    _write_stub(kit.stubs / "open", 'printf \'%s\\n\' "open $*" >> "$HOME/calls.log"\nexit 1\n')
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    assert calls.index(f"open --env HOME={kit.home} {kit.bundle}") < calls.index("spine-app")
    assert "starting its program directly" in out.stdout


@darwin_only
@darwin_only
def test_a_missing_icon_stops_before_anything_changes(kit):
    (kit.zipdir / "spine.icns").unlink()
    out = kit.run()
    assert out.returncode == 1
    assert "spine.icns is missing" in out.stderr
    assert kit.calls() == ["uv tool dir --bin"]
    assert not kit.bundle.exists()


def test_a_bin_folder_the_shortcut_cannot_name_stops_before_anything_changes(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "bin_dir").write_text(f'{kit.home}/b"in\n', encoding="utf-8")
    out = kit.run()
    assert out.returncode == 1
    assert "cannot make the shortcut" in out.stderr
    assert kit.calls() == ["uv tool dir --bin"]


def test_update_quits_the_running_app_first(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    install = kit.install_call
    assert calls.index("spine-app --quit") < calls.index(install) < calls.index("spine-app")


def test_update_quits_thalamus_first(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    quit_thalamus = "thalamus app --quit"
    assert calls.index("spine-app --quit") < calls.index(quit_thalamus) < calls.index(
        kit.install_call) < calls.index(kit.thalamus_install_call)
    assert [c for c in calls if c.startswith("thalamus")] == [quit_thalamus]


@pytest.mark.parametrize("args", [(), ("--uninstall",)])
def test_failing_thalamus_quit_does_not_stop_the_install(kit, args):
    # Neither an update nor an uninstall waits on Thalamus: it says so and goes on.
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "thalamus_quit_rc").write_text("1")
    out = kit.run(*args)
    assert out.returncode == 0, out.stderr
    if args:
        calls = kit.calls()
        assert calls.index("thalamus app --quit") < calls.index("uv tool uninstall thalamus")
    else:
        calls = kit.wait_for_start()
        assert calls.index("thalamus app --quit") < calls.index(kit.thalamus_install_call)
    assert "thalamus app --quit: rc 1" in out.stdout


QUIT_RC2 = ("install.sh: Spine did not stop, or its instance folder could not be read "
            "(spine-app --quit: rc 2); quit it with Beenden and run this script again\n")


def _quit_failed(kit: Kit, rc: int) -> str:
    """The message of install.sh when spine-app --quit ends with `rc` (not 0)."""
    if rc == 2:
        return QUIT_RC2
    return (f"install.sh: could not run spine-app --quit (rc {rc}). If Spine is not running, "
            f'remove the broken installation with "{kit.stubs}/uv" tool uninstall spine and '
            "run this script again\n")


@pytest.mark.parametrize("rc", [2, 1])
def test_update_stops_when_the_app_does_not_quit(kit, rc):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "quit_rc").write_text(str(rc))
    out = kit.run()
    assert out.returncode == 1
    assert out.stderr == _quit_failed(kit, rc)
    calls = kit.calls()
    assert "spine-app --quit" in calls
    assert not any(c.startswith("uv tool install") for c in calls), calls


@darwin_only
def test_missing_git_stops_with_the_one_liner(kit):
    # Without a git stub the script finds /usr/bin/git, Apple's placeholder, which counts only
    # when xcode-select -p succeeds.
    (kit.stubs / "git").unlink()
    _write_stub(kit.stubs / "xcode-select",
                'printf \'%s\\n\' "xcode-select $*" >> "$HOME/calls.log"\nexit 1\n')
    out = kit.run()
    assert out.returncode == 1
    assert "xcode-select --install" in out.stderr
    assert "xcode-select -p" in kit.calls()
    assert not any(c.startswith("uv") for c in kit.calls())


def test_missing_uv_is_fetched_with_the_official_installer(kit):
    kit.without_uv()
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    fetch = "curl -LsSf https://astral.sh/uv/install.sh"
    install = kit.install_call
    assert calls.index(fetch) < calls.index(install) < calls.index("spine-app")


def test_fetched_uv_is_found_in_xdg_bin_home(kit):
    # uv's installer puts uv in $XDG_BIN_HOME when it is set, as install.ps1 knows as well.
    kit.without_uv()
    xdg_bin = kit.home / "xdg bin"
    out = kit.run(env={"XDG_BIN_HOME": str(xdg_bin)})
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    assert kit.install_call in calls
    assert (xdg_bin / "uv").exists()
    assert not (kit.bin / "uv").exists()


def test_a_relative_script_path_ignores_cdpath(kit, tmp_path):
    # With CDPATH set, cd "spine app 0.1.0" would go to the decoy folder of that name (no wheel).
    decoy = tmp_path / "decoy"
    (decoy / kit.zipdir.name).mkdir(parents=True)
    out = kit.run(env={"CDPATH": str(decoy)}, cwd=kit.zipdir.parent,
                  script=f"{kit.zipdir.name}/install.sh")
    assert out.returncode == 0, out.stderr
    assert kit.install_call in kit.wait_for_start()


def test_missing_uv_that_the_installer_does_not_bring_stops(kit):
    kit.without_uv()
    _write_stub(kit.stubs / "curl", 'printf \'%s\\n\' "curl $*" >> "$HOME/calls.log"\nexit 7\n')
    out = kit.run()
    assert out.returncode == 1
    assert "proxy" in out.stderr
    assert not any(c.startswith("uv") for c in kit.calls())


@pytest.mark.parametrize("wheels", [[], [WHEEL, "spine-0.2.0-py3-none-any.whl"]])
def test_wheel_count_must_be_one(kit, wheels):
    kit.wheel.unlink()
    for name in wheels:
        (kit.zipdir / name).write_bytes(b"")
    out = kit.run()
    assert out.returncode == 1
    assert str(kit.zipdir) in out.stderr
    assert f"found {len(wheels)}" in out.stderr
    assert kit.calls() == []


@pytest.mark.parametrize("wheels", [[], [THALAMUS_WHEEL, "thalamus-0.2.0-py3-none-any.whl"]])
def test_thalamus_wheel_count(kit, wheels):
    (kit.zipdir / THALAMUS_WHEEL).unlink()
    for name in wheels:
        (kit.zipdir / name).write_bytes(b"")
    out = kit.run()
    assert out.returncode == 1
    assert out.stderr == (f"install.sh: found {len(wheels)} wheels (thalamus-*-py3-none-any.whl) "
                          f"in {kit.zipdir}, expected exactly one\n")
    assert kit.calls() == []


def test_unknown_argument_is_an_error(kit):
    out = kit.run("--uninstal")
    assert out.returncode == 2
    assert "--uninstal" in out.stderr
    assert kit.calls() == []
    two = kit.run("--uninstall", "--help")
    assert two.returncode == 2
    assert kit.calls() == []


def test_help_prints_the_usage(kit):
    out = kit.run("--help")
    assert out.returncode == 0
    assert "--uninstall" in out.stdout
    assert kit.calls() == []


def test_uninstall_removes_app_and_shortcut_keeps_the_instance(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    instance = kit.home / "Library" / "Application Support" / "spine"
    instance.mkdir(parents=True)
    (instance / "spine.toml").write_text("")
    thalamus_instance = instance.parent / "thalamus"
    kit.forget_calls()
    out = kit.run("--uninstall")
    assert out.returncode == 0, out.stderr
    calls = kit.calls()
    assert calls.index("spine-app --quit") < calls.index("uv tool uninstall spine")
    assert not (kit.bin / "spine-app").exists()
    assert not kit.bundle.exists()
    assert (instance / "spine.toml").exists()
    if sys.platform == "darwin":
        assert str(instance) in out.stdout
        assert str(thalamus_instance) in out.stdout


def test_uninstall_removes_thalamus(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    out = kit.run("--uninstall")
    assert out.returncode == 0, out.stderr
    calls = kit.calls()
    assert calls.index("spine-app --quit") < calls.index("thalamus app --quit") < calls.index(
        "uv tool uninstall thalamus")
    assert not (kit.bin / "thalamus").exists()
    assert "removed Thalamus" in out.stdout


def test_uninstall_without_thalamus_leaves_it_alone(kit):
    # A Spine installed before Thalamus came along: nothing to quit or remove.
    assert kit.run().returncode == 0
    kit.wait_for_start()
    (kit.bin / "thalamus").unlink()
    kit.forget_calls()
    out = kit.run("--uninstall")
    assert out.returncode == 0, out.stderr
    calls = kit.calls()
    assert "uv tool uninstall spine" in calls
    assert not any("thalamus" in c for c in calls), calls


@pytest.mark.parametrize("rc", [2, 1])
def test_uninstall_stops_when_the_app_does_not_quit(kit, rc):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "quit_rc").write_text(str(rc))
    out = kit.run("--uninstall")
    assert out.returncode == 1
    assert out.stderr == _quit_failed(kit, rc)
    assert "uv tool uninstall spine" not in kit.calls()
    assert (kit.bin / "spine-app").exists()


def test_uninstall_stops_when_uv_cannot_list_its_tools(kit):
    # Not a silent skip: Spine would stay installed while the script reports success.
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "list_rc").write_text("1")
    out = kit.run("--uninstall")
    assert out.returncode == 1
    assert "uv tool list failed" in out.stderr
    assert "uv tool uninstall spine" not in kit.calls()
    assert (kit.bin / "spine-app").exists()


def test_uninstall_without_install_is_clean(kit):
    kit.without_uv()
    out = kit.run("--uninstall")
    assert out.returncode == 0, out.stderr
    assert not any(c.startswith("curl") for c in kit.calls())
    assert not (kit.home / "Library" / "Application Support" / "spine").exists()
    assert not (kit.home / ".local" / "bin" / "uv").exists()
