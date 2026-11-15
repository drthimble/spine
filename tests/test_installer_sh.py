# tests/test_installer_sh.py
"""tools/installer/install.sh against stubs: uv, git, curl and spine-app are small sh scripts that
append their call to $HOME/calls.log. HOME is a tmp folder, PATH holds the stubs and the system
folders only, and the environment is otherwise empty, so no run touches the real profile."""
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "installer" / "install.sh"
WHEEL = "spine-0.1.0-py3-none-any.whl"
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

    def run(self, *args: str) -> subprocess.CompletedProcess:
        env = {"HOME": str(self.home), "PATH": f"{self.stubs}:/usr/bin:/bin"}
        return subprocess.run(["/bin/sh", str(self.zipdir / "install.sh"), *args], env=env,
                              capture_output=True, text=True, timeout=60)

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
    (zipdir / WHEEL).write_bytes(b"")

    _write_stub(templates / "spine-app", """\
printf '%s\\n' "spine-app${*:+ $*}" >> "$HOME/calls.log"
if [ -f "$HOME/quit_rc" ]; then exit "$(cat "$HOME/quit_rc")"; fi
""")
    _write_stub(templates / "uv", f"""\
printf '%s\\n' "uv $*" >> "$HOME/calls.log"
bin="$HOME/.local/bin"
case "$*" in
  "tool dir --bin") printf '%s\\n' "$bin" ;;
  "tool install --force "*)
    mkdir -p "$bin"
    cp '{templates}/spine-app' "$bin/spine-app" ;;
  "tool list") if [ -e "$bin/spine-app" ]; then printf 'spine v0.1.0\\n- spine\\n- spine-app\\n'; fi ;;
  "tool uninstall spine") rm -f "$bin/spine-app" ;;
  *) echo "uv stub: unexpected call: $*" >&2; exit 99 ;;
esac
""")
    shutil.copy(templates / "uv", stubs / "uv")
    _write_stub(stubs / "git", 'printf \'%s\\n\' "git $*" >> "$HOME/calls.log"\n')
    # Prints a script that does what the official installer does to the stub world: uv in
    # ~/.local/bin.
    _write_stub(stubs / "curl", f"""\
printf '%s\\n' "curl $*" >> "$HOME/calls.log"
cat <<'EOS'
mkdir -p "$HOME/.local/bin"
cp '{templates}/uv' "$HOME/.local/bin/uv"
EOS
""")
    return Kit(home=home, zipdir=zipdir, stubs=stubs, templates=templates)


def test_install_runs_the_steps_in_order(kit):
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    install = f"uv tool install --force {kit.wheel}[app]"
    assert install in calls
    assert calls.index(install) < calls.index("spine-app")
    # There was no spine-app yet, so nothing to quit.
    assert "spine-app --quit" not in calls
    assert str(kit.bin) in out.stdout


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
    program = kit.bundle / "Contents" / "MacOS" / "Spine"
    assert program.stat().st_mode & stat.S_IXUSR
    assert f'"{kit.bin}/spine-app"' in program.read_text(encoding="utf-8")
    assert str(kit.bundle) in out.stdout


def test_update_quits_the_running_app_first(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    out = kit.run()
    assert out.returncode == 0, out.stderr
    calls = kit.wait_for_start()
    install = f"uv tool install --force {kit.wheel}[app]"
    assert calls.index("spine-app --quit") < calls.index(install) < calls.index("spine-app")


def test_update_stops_when_the_app_does_not_quit(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "quit_rc").write_text("2")
    out = kit.run()
    assert out.returncode == 1
    assert "Beenden" in out.stderr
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
    install = f"uv tool install --force {kit.wheel}[app]"
    assert calls.index(fetch) < calls.index(install) < calls.index("spine-app")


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


def test_uninstall_stops_when_the_app_does_not_quit(kit):
    assert kit.run().returncode == 0
    kit.wait_for_start()
    kit.forget_calls()
    (kit.home / "quit_rc").write_text("2")
    out = kit.run("--uninstall")
    assert out.returncode == 1
    assert "Beenden" in out.stderr
    assert "uv tool uninstall spine" not in kit.calls()
    assert (kit.bin / "spine-app").exists()


def test_uninstall_without_install_is_clean(kit):
    kit.without_uv()
    out = kit.run("--uninstall")
    assert out.returncode == 0, out.stderr
    assert not any(c.startswith("curl") for c in kit.calls())
    assert not (kit.home / "Library" / "Application Support" / "spine").exists()
    assert not (kit.home / ".local" / "bin" / "uv").exists()
