# tests/test_installer_windows.py
"""tools/installer/install.ps1 and install.cmd, checked without Windows: the static tests guard
the Windows pitfalls the scripts must avoid (Windows PowerShell 5.1 reads a script without BOM
in the ANSI code page, indexes "$x[app]", aborts on redirected native stderr, does not stop on
native exit codes, and & neither waits for a GUI program nor sets its exit code). With pwsh on
PATH the script is also parsed and its argument check run; the full run is part of the Windows
check of the stage."""
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PS1 = ROOT / "tools" / "installer" / "install.ps1"
CMD = ROOT / "tools" / "installer" / "install.cmd"
needs_pwsh = pytest.mark.skipif(shutil.which("pwsh") is None, reason="needs pwsh on PATH")


def _code_lines() -> list[str]:
    """The lines of install.ps1 without whole-line comments and without the here-string of the
    usage text (it is text, not code)."""
    lines, in_here_string = [], False
    for line in PS1.read_text(encoding="ascii").splitlines():
        if in_here_string:
            in_here_string = not line.startswith("'@")
            continue
        if line.rstrip().endswith("@'"):
            in_here_string = True
        if not line.lstrip().startswith("#"):
            lines.append(line)
    return lines


def _double_quoted_strings() -> list[str]:
    return [s for line in _code_lines() for s in re.findall(r'"[^"]*"', line)]


def test_ps1_and_cmd_are_ascii():
    for path in (PS1, CMD):
        path.read_bytes().decode("ascii")


def test_ps1_never_indexes_the_wheel_path():
    # In PowerShell "$wheel[app]" is the element app of $wheel, not the path followed by [app].
    offenders = [s for s in _double_quoted_strings() if re.search(r"\$\w+(\.\w+)*\[app\]", s)]
    assert offenders == []
    # The extra is appended outside a string, so the check above is not vacuous.
    assert "'[app]'" in PS1.read_text(encoding="ascii")


def test_ps1_never_follows_a_variable_with_a_colon_in_a_string():
    # "$name: text" is a parse error in PowerShell ($name: reads as a drive-qualified variable).
    offenders = [s for s in _double_quoted_strings() if re.search(r"\$\w+:(\s|\"|$)", s)]
    assert offenders == []


def test_ps1_declares_the_uninstall_switch_and_strict_errors():
    text = PS1.read_text(encoding="ascii")
    assert "[switch]$Uninstall" in text
    assert "$ErrorActionPreference = 'Stop'" in text


def test_ps1_rejects_extra_arguments_itself():
    # Without [CmdletBinding()] every argument the param block does not bind lands in $args,
    # also an unknown -Name; with it PowerShell would reject them itself, with exit code 1.
    code = "\n".join(_code_lines())
    assert "CmdletBinding" not in code
    assert re.search(r"\$args\.Count -gt 0", code)
    assert "exit 2" in code


def test_ps1_checks_the_exit_code_of_every_native_call():
    # $ErrorActionPreference = 'Stop' ignores native exit codes: every call of a program held in
    # a variable goes through the one helper that checks $LASTEXITCODE.
    code = "\n".join(_code_lines())
    assert re.findall(r"&\s*\$\w+", code) == ["& $FilePath"]
    assert "$LASTEXITCODE" in code


def test_ps1_never_redirects_native_stderr():
    # Under 5.1, 2>&1 or 2>$null turns each stderr line of a native program into an error
    # record, and with Stop the first progress line of uv would abort the script.
    offenders = [line for line in _code_lines() if re.search(r"2>|\*>", line)]
    assert offenders == []


def test_ps1_quits_the_gui_program_with_start_process():
    # spine-app.exe is a GUI program: & would neither wait for it nor set $LASTEXITCODE.
    # thalamus.exe is a console program, quit the same way with its window hidden.
    quit_lines = [line for line in _code_lines() if "'--quit'" in line]
    assert len(quit_lines) == 2, quit_lines
    for line in quit_lines:
        assert "Start-Process" in line and "-Wait" in line and "-PassThru" in line, line
    [thalamus] = [line for line in quit_lines if "'app','--quit'" in line]
    assert "-WindowStyle Hidden" in thalamus, thalamus


def test_ps1_enables_tls12_in_the_process_that_fetches_uv():
    # The official uv installer runs in its own powershell.exe: TLS 1.2 switched on in this
    # process would not reach it.
    assert "'https://astral.sh/uv/install.ps1'" in PS1.read_text(encoding="ascii")
    lines = [line for line in _code_lines() if "irm " in line]
    assert lines, "no irm call"
    for line in lines:
        assert "powershell.exe" in line and "Tls12" in line, line


def test_ps1_installs_with_a_python_of_uvs_own_matching_the_project():
    # A fresh machine may only have a Python older than requires-python, which uv would pick, or
    # none at all, where a range would let uv fetch a newer Python than the suite is tested on.
    # So one exact minor version, the floor of requires-python.
    requires = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"]["requires-python"]
    code = "\n".join(_code_lines())
    # Spine and Thalamus get the same one.
    spine, thalamus = re.findall(r"'--python', '([^']*)'", code)
    assert re.fullmatch(r"3\.\d+", spine), spine
    assert requires == ">=" + spine
    assert thalamus == spine
    # Set around the installs only, and restored, so that the app started after them does not
    # inherit it.
    set_at = code.index("$env:UV_PYTHON_PREFERENCE = 'only-managed'")
    installs_at = [m.start() for m in re.finditer("'--python'", code)]
    restore_at = code.index("$env:UV_PYTHON_PREFERENCE = $savedPreference")
    assert set_at < installs_at[0] < installs_at[1] < restore_at
    assert restore_at < code.index("Start-Process -FilePath $app ")
    assert code.count("$env:UV_PYTHON_PREFERENCE = 'only-managed'") == 1


def test_ps1_quit_messages_tell_rc_2_from_a_spine_app_that_did_not_run():
    code = "\n".join(_code_lines())
    assert ("Die 'Spine did not stop, or its instance folder could not be read (spine-app "
            "--quit: rc 2); quit it with Beenden and run this script again'") in code
    assert ('Die "could not run spine-app --quit (rc $rc). If Spine is not running, remove the '
            'broken installation with `"$Uv`" tool uninstall spine and run this script again"'
            ) in code
    # Both callers hand uv over, so the message names it.
    assert len(re.findall(r"Stop-RunningApp .+ \$uv$", code, re.MULTILINE)) == 2


def test_ps1_failed_install_points_to_beenden_and_uninstall():
    # A command of Spine that still runs (one that outlived an app ended in the Task Manager)
    # keeps a file of the environment in use, which uv cannot replace; a failed install may leave
    # the environment half removed. The message says the failure first, then what to do.
    code = "\n".join(_code_lines())
    installs = [line for line in _code_lines() if "@('tool', 'install'" in line]
    assert len(installs) == 2, installs
    [spine] = [line for line in installs if line.rstrip().endswith(" $installHint")]
    [thalamus] = [line for line in installs if line.rstrip().endswith(" $thalamusHint")]
    assert "$wheel.FullName + '[app]'" in spine, spine
    assert "$thalamusWheel.FullName)" in thalamus, thalamus
    # Thalamus's hint names Thalamus, not Spine.
    thalamus_hint = re.search(r'^\s*\$thalamusHint = "(.*)"$', code, re.MULTILINE).group(1)
    assert "Thalamus may still be running" in thalamus_hint
    assert ('remove its installation with `"$uv`" tool uninstall thalamus and run this script '
            'again') in thalamus_hint
    assert "uninstall spine" not in thalamus_hint and "run of Spine" not in thalamus_hint
    # Both ways to quit it: on its own page, or with Stop on Spine's overview. The uninstall says
    # the same.
    quit_it = "quit it on its page or with Stop (Stoppen) on the overview of Spine"
    assert quit_it in thalamus_hint
    [uninstall] = [line for line in _code_lines() if "@('tool', 'uninstall', 'thalamus')" in line]
    assert quit_it in uninstall, uninstall
    hint = re.search(r'^\s*\$installHint = "(.*)"$', code, re.MULTILINE).group(1)
    assert "quit Spine first with Beenden -> Lauf abbrechen und beenden" in hint
    assert ('remove the installation with `"$uv`" tool uninstall spine and run this script '
            'again') in hint
    # The same for the uninstall, which a file in use stops as well.
    [uninstall] = [line for line in _code_lines() if "@('tool', 'uninstall', 'spine')" in line]
    assert "'If Windows reported a file in use, a run of Spine may still be going on" in uninstall
    [thalamus] = [line for line in _code_lines()
                  if "@('tool', 'uninstall', 'thalamus')" in line]
    assert "'If Windows reported a file in use, Thalamus may still be running" in thalamus
    assert code.index("Stop-Thalamus $bin\n        $tools = ") < code.index(
        "@('tool', 'uninstall', 'thalamus')")
    helper = code[code.index("function Invoke-Native"):code.index("function Find-Wheel")]
    assert "[string]$Hint" in helper
    told, hinted = helper.index('WriteLine("install.ps1: $reason")'), helper.index("Die $Hint")
    assert told < hinted < helper.index("Die $reason")


def test_cmd_stops_when_the_ps1_is_not_next_to_it():
    # Opened from inside the zip, Windows extracts install.cmd alone to a temporary folder.
    text = CMD.read_text(encoding="ascii")
    check = text.index('if not exist "%~dp0install.ps1" (')
    block = text[check:text.index(")", check)]
    assert "extract the whole zip first" in block
    assert "pause" in block and "exit /b 1" in block
    assert check < text.index("powershell.exe")


def test_cmd_starts_the_ps1_with_bypass_and_passes_arguments():
    text = CMD.read_text(encoding="ascii")
    assert '-ExecutionPolicy Bypass -File "%~dp0install.ps1" %*' in text
    assert "pause" in text
    assert re.search(r"exit /b %\w+%", text)


@needs_pwsh
def test_ps1_parses():
    command = ("$errors = $null; "
               "[void][System.Management.Automation.Language.Parser]::ParseFile("
               "$env:SPINE_PS1, [ref]$null, [ref]$errors); "
               "if ($errors) { $errors | ForEach-Object { $_.ToString() }; exit 1 }")
    out = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                         env={**os.environ, "SPINE_PS1": str(PS1)}, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr


@needs_pwsh
def test_ps1_argument_errors_and_help(tmp_path):
    # The argument check comes before anything else, so these runs touch nothing.
    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(PS1),
                               *args], cwd=tmp_path, capture_output=True, text=True, timeout=60)

    for args in (["-Bogus"], ["extra"], ["-Uninstall", "-Help"]):
        out = run(*args)
        assert out.returncode == 2, (args, out.stdout, out.stderr)
        assert "install.ps1: " in out.stderr
    help_ = run("-Help")
    assert help_.returncode == 0, help_.stderr
    assert "-Uninstall" in help_.stdout
