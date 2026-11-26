# Installs, updates or uninstalls Spine on Windows from the unpacked zip: the wheel next to this
# script goes into its own environment with uv, and a Start menu entry Spine starts the app. The
# wheel of Thalamus next to it goes into an environment of its own as well, without an entry.
# Start it with a double-click on install.cmd (next to this file), which runs
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1 [-Uninstall | -Help]
#
# This file must stay ASCII: Windows PowerShell 5.1 reads a script without BOM in the ANSI code
# page, so any other character would be garbled or break the parse.
#
# Arguments: no [CmdletBinding()] on purpose. In a script without it, PowerShell binds -Uninstall
# and -Help (also by an unambiguous prefix, e.g. -Un) and puts every other argument into $args,
# an unknown -Name as well as a positional one; the check below turns them into exit code 2 with
# a message. With [CmdletBinding()] PowerShell would reject them itself, with its own message
# and exit code 1.
param([switch]$Uninstall, [switch]$Help)

$ErrorActionPreference = 'Stop'

$uvInstaller = 'https://astral.sh/uv/install.ps1'

function Show-Usage {
    @'
usage: install.cmd [-Uninstall | -Help]
   or: powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1 [-Uninstall | -Help]

Without an argument, installs Spine and Thalamus from the wheels next to this script, or
updates them: quits a running Spine and Thalamus, installs both wheels with uv (fetching uv
first if it is missing), makes the Start menu entry Spine and starts Spine once. Thalamus runs
when it is switched on in Spine's settings, or by hand with thalamus app --include <spine.toml>;
after that (or once the switch has been on), thalamus app is enough.

  -Uninstall  quits Spine and Thalamus and removes both and Spine's Start menu entry; the
              instance folders with your data and uv itself stay
  -Help       shows this text
'@
}

function Say([string]$Message) {
    Write-Host "install.ps1: $Message"
}

function Die([string]$Message) {
    [Console]::Error.WriteLine("install.ps1: $Message")
    exit 1
}

function Exit-BadArguments([string]$Message) {
    [Console]::Error.WriteLine("install.ps1: $Message")
    [Console]::Error.Write((Show-Usage | Out-String))
    exit 2
}

# The instance folder of spine_app.instance.default_home: %LOCALAPPDATA%\spine; Thalamus puts
# its own in the same place, %LOCALAPPDATA%\thalamus.
function Get-InstanceDir([string]$Name = 'spine') {
    $local = $env:LOCALAPPDATA
    if (-not $local) {
        $local = Join-Path $env:USERPROFILE 'AppData\Local'
    }
    Join-Path $local $Name
}

# The Start menu entry. 'Programs' is the user's Start menu programs folder; it follows a folder
# redirection (e.g. to a network share), which a path built from %APPDATA% would miss.
function Get-ShortcutPath {
    $programs = [Environment]::GetFolderPath('Programs')
    if (-not $programs) {
        Die 'cannot find the Start menu programs folder of this user'
    }
    Join-Path $programs 'Spine.lnk'
}

# Runs a native program and aborts with its command line when its exit code is not 0:
# $ErrorActionPreference = 'Stop' does not look at the exit codes of native programs. Returns
# what the program writes to stdout; its stderr goes to the console untouched (never redirect
# it: under 5.1, 2>&1 or 2>$null turns every stderr line into an error record). A $Hint, when
# given, follows the failure as a line of its own: what to do about it.
function Invoke-Native([string]$Failure, [string]$FilePath, [string[]]$ArgumentList, [string]$Hint) {
    # Here the exit code alone decides. Should the host itself redirect stderr (e.g. when the
    # output of install.ps1 goes to a file), 5.1 makes error records of the program's stderr
    # even so, and with Stop the first progress line of uv would abort the script.
    $ErrorActionPreference = 'Continue'
    # PowerShell decodes the stdout of a native program with [Console]::OutputEncoding, by
    # default the OEM code page; uv writes UTF-8 into a pipe, and the path of a profile folder
    # whose name holds an umlaut would come back garbled.
    $savedEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
    } catch {
        # No console to set it on: the default decoding stays, which garbles only non-ASCII.
    }
    # Reset, so that a program that does not even start (with Continue only an error record)
    # cannot pass with the exit code of an earlier call.
    $global:LASTEXITCODE = $null
    try {
        $output = & $FilePath @ArgumentList
        $rc = $LASTEXITCODE
    } finally {
        try { [Console]::OutputEncoding = $savedEncoding } catch { }
    }
    if ($rc -ne 0) {
        $line = (@($FilePath) + $ArgumentList | ForEach-Object {
            if ($_ -match '\s') { '"' + $_ + '"' } else { $_ }
        }) -join ' '
        if ($null -eq $rc) {
            $reason = "$Failure (it did not start): $line"
        } else {
            $reason = "$Failure (rc $rc): $line"
        }
        if ($Hint) {
            [Console]::Error.WriteLine("install.ps1: $reason")
            Die $Hint
        }
        Die $reason
    }
    $output
}

# The one wheel of the project $Project next to this script, as a FileInfo: exactly one must lie
# there, so that an update never installs a stale one by accident. -LiteralPath, because a
# folder name may hold [ or ], which -Path would read as a wildcard.
function Find-OneWheel([string]$Project) {
    $here = $PSScriptRoot
    $pattern = $Project + '-*-py3-none-any.whl'
    # -Filter also matches 8.3 short names; -like checks the long name.
    $wheels = @(Get-ChildItem -LiteralPath $here -Filter $pattern -File |
        Where-Object { $_.Name -like $pattern })
    if ($wheels.Count -ne 1) {
        Die "found $($wheels.Count) wheels ($pattern) in $here, expected exactly one"
    }
    $wheels[0]
}

function Find-Wheel {
    Find-OneWheel 'spine'
}

function Find-ThalamusWheel {
    Find-OneWheel 'thalamus'
}

function Get-WheelVersion($Wheel) {
    $Wheel.Name -replace '^(spine|thalamus)-', '' -replace '-py3-none-any\.whl$', ''
}

function Assert-Git {
    if (-not (Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {
        [Console]::Error.WriteLine('install.ps1: git is missing. Install it with: winget install Git.Git')
        [Console]::Error.WriteLine('install.ps1: then run this script again.')
        exit 1
    }
}

# Where the official installer of uv puts uv.exe: $env:UV_INSTALL_DIR when set, else
# $env:XDG_BIN_HOME, else $env:XDG_DATA_HOME\..\bin, else %USERPROFILE%\.local\bin; older
# installers used %USERPROFILE%\.cargo\bin.
function Get-UvCandidates {
    $dirs = @()
    if ($env:UV_INSTALL_DIR) {
        $dirs += $env:UV_INSTALL_DIR
        $dirs += Join-Path $env:UV_INSTALL_DIR 'bin'
    }
    if ($env:XDG_BIN_HOME) {
        $dirs += $env:XDG_BIN_HOME
    }
    if ($env:XDG_DATA_HOME) {
        $dirs += Join-Path $env:XDG_DATA_HOME '..\bin'
    }
    $dirs += Join-Path $env:USERPROFILE '.local\bin'
    $dirs += Join-Path $env:USERPROFILE '.cargo\bin'
    $dirs | ForEach-Object { Join-Path $_ 'uv.exe' }
}

# The path of uv.exe in the folders of Get-UvCandidates, or $null.
function Find-UvInstalled {
    foreach ($candidate in Get-UvCandidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}

# The path of the uv on PATH or where its official installer puts it, or $null.
function Find-Uv {
    $command = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($command) {
        return $command.Path
    }
    Find-UvInstalled
}

# Like Find-Uv, but fetches uv with its official installer when there is none. That installer
# adds its folder to the user's PATH for later windows, not to this process, hence the lookup in
# its folders afterwards.
function Get-OrInstallUv {
    $uv = Find-Uv
    if ($uv) {
        return $uv
    }
    Say "uv is missing; fetching it with its official installer ($uvInstaller)"
    # In its own process, as uv documents it. TLS 1.2 is switched on in that process: older
    # .NET defaults offer only TLS 1.0/1.1, which astral.sh and GitHub refuse; setting it here
    # would not reach the child. A failed download or install shows in the check below, with a
    # clearer message, so the exit code is not checked. Continue for the reason given in
    # Invoke-Native; Out-Host keeps the installer's output out of this function's return value.
    & {
        $ErrorActionPreference = 'Continue'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; irm $uvInstaller | iex" | Out-Host
    }
    $uv = Find-UvInstalled
    if (-not $uv) {
        Die 'uv could not be installed. Check the network or ask about a proxy, then run this script again.'
    }
    $uv
}

function Get-ToolBin([string]$Uv) {
    $bin = "$(Invoke-Native 'uv tool dir --bin failed' $Uv @('tool', 'dir', '--bin'))".Trim()
    if (-not $bin) {
        Die 'uv tool dir --bin printed no folder'
    }
    $bin
}

# Stops a running Spine before anything changes: an update must not swap the files of a running
# app (Windows would refuse to replace spine-app.exe anyway), and a Spine that does not stop
# leaves everything as it was. spine-app.exe is a GUI program (made by uv for gui-scripts): &
# would neither wait for it nor set $LASTEXITCODE, so Start-Process waits and hands back the
# exit code. The working folder is $bin, not this folder, which a running program would lock.
# rc 2 is spine-app's own answer (it did not stop, or the instance could not be read); any other
# rc means spine-app itself did not run, e.g. an installation whose environment is broken.
function Stop-RunningApp([string]$App, [string]$Bin, [string]$Uv) {
    if (-not (Test-Path -LiteralPath $App -PathType Leaf)) {
        return
    }
    $process = Start-Process -FilePath $App -ArgumentList '--quit' -WorkingDirectory $Bin -Wait -PassThru
    $rc = $process.ExitCode
    if ($rc -eq 2) {
        Die 'Spine did not stop, or its instance folder could not be read (spine-app --quit: rc 2); quit it with Beenden and run this script again'
    }
    if ($rc -ne 0) {
        Die "could not run spine-app --quit (rc $rc). If Spine is not running, remove the broken installation with `"$Uv`" tool uninstall spine and run this script again"
    }
}

# Stops a running Thalamus before its files are swapped (Windows would refuse to replace them
# while it runs). thalamus.exe is a console program: Start-Process waits for it and hands back
# the exit code, with its window hidden instead of a console flashing up. Unlike Spine, a
# Thalamus that does not stop holds nothing up: should it still hold its files, the install
# below fails with uv's message and the hint.
function Stop-Thalamus([string]$Bin) {
    $thalamus = Join-Path $Bin 'thalamus.exe'
    if (-not (Test-Path -LiteralPath $thalamus -PathType Leaf)) {
        return
    }
    try {
        $process = Start-Process -FilePath $thalamus -ArgumentList 'app','--quit' -WorkingDirectory $Bin -Wait -PassThru -WindowStyle Hidden
    } catch {
        Say "could not run thalamus app --quit ($($_.Exception.Message)); going on"
        return
    }
    if ($process.ExitCode -ne 0) {
        Say "Thalamus did not stop (thalamus app --quit: rc $($process.ExitCode)); going on"
    }
}

# The Spine icon of the installed package (spine_app\web\static\spine.ico, also the app's
# favicon) in the environment uv made for the tool: <uv tool dir>\spine\Lib\site-packages. It
# goes away with the uninstall and changes with an update. $null, with a note, where it is not
# found: the shortcut then shows the icon of spine-app.exe, it starts Spine all the same.
function Get-AppIcon([string]$Uv) {
    $tools = "$(Invoke-Native 'uv tool dir failed' $Uv @('tool', 'dir'))".Trim()
    if (-not $tools) {
        Say 'uv tool dir printed no folder; the shortcut shows the icon of spine-app.exe'
        return $null
    }
    $icon = Join-Path $tools 'spine\Lib\site-packages\spine_app\web\static\spine.ico'
    if (Test-Path -LiteralPath $icon -PathType Leaf) {
        return $icon
    }
    Say "the Spine icon is not at $icon; the shortcut shows the icon of spine-app.exe"
    $null
}

# Makes or replaces the Start menu entry; WScript.Shell is the stock way to write a .lnk.
function New-Shortcut([string]$Path, [string]$App, [string]$Bin, [string]$Icon) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = $App
    $shortcut.WorkingDirectory = $Bin
    $shortcut.Description = 'Spine: the local app (opens in the browser)'
    if ($Icon) {
        $shortcut.IconLocation = "$Icon,0"
    }
    $shortcut.Save()
}

# Whether $Folder is on the PATH a new window gets: the user and machine PATH from the registry,
# where uv's installer and uv tool update-shell write it, which this process does not see.
function Test-OnPath([string]$Folder) {
    $want = $Folder.TrimEnd('\')
    foreach ($scope in 'Process', 'User', 'Machine') {
        $value = [Environment]::GetEnvironmentVariable('Path', $scope)
        if (-not $value) {
            continue
        }
        foreach ($entry in $value.Split(';')) {
            if ([Environment]::ExpandEnvironmentVariables($entry).TrimEnd('\') -ieq $want) {
                return $true
            }
        }
    }
    return $false
}

function Install-Spine {
    # Every check that can abort comes before anything changes.
    $wheel = Find-Wheel
    $version = Get-WheelVersion $wheel
    $thalamusWheel = Find-ThalamusWheel
    $thalamusVersion = Get-WheelVersion $thalamusWheel
    Assert-Git
    $lnk = Get-ShortcutPath
    $uv = Get-OrInstallUv
    $bin = Get-ToolBin $uv
    $app = Join-Path $bin 'spine-app.exe'
    Stop-RunningApp $app $bin $uv
    Stop-Thalamus $bin

    Say "installing Spine $version with uv"
    # A command of a run that outlived the app keeps files of the environment in use, which uv
    # cannot replace: spine-app --quit cancels a running command, but one of an app ended
    # otherwise (the Task Manager, a crash) may run on. A failed install may also leave the
    # environment half removed.
    $installHint = "If Windows reported a file in use, a run of Spine may still be going on: wait a few minutes (or sign out of Windows and in again) and run this script again; to update during a run, quit Spine first with Beenden -> Lauf abbrechen und beenden. If it keeps failing, remove the installation with `"$uv`" tool uninstall spine and run this script again; your data stay."
    # The same for Thalamus: a Thalamus that did not quit (Stop-Thalamus goes on) keeps its files
    # in use.
    $thalamusHint = "If Windows reported a file in use, Thalamus may still be running: quit it on its page or with Stop (Stoppen) on the overview of Spine (or sign out of Windows and in again) and run this script again. If it keeps failing, remove its installation with `"$uv`" tool uninstall thalamus and run this script again; your data stay."
    # The extra is appended outside a string: in PowerShell "$wheel[app]" would index $wheel.
    # --force also takes a rebuilt wheel of the version that is already installed. uv uses a
    # Python of its own (only-managed, fetched from GitHub once): otherwise it would take
    # whatever Python it finds first, which the wheel's requires-python may refuse. The variable
    # is set for these calls and restored, so that the app started below does not inherit it.
    # Everyone gets the one minor version the suite is tested on (uv takes its newest patch):
    # requires-python is only a floor, and a range would let uv pick the newest Python on a
    # fresh machine, for which a dependency may have no wheel yet. Thalamus goes into an
    # environment of its own, with the same Python; no Start menu entry and no start: it runs
    # when it is switched on in Spine's settings, or by hand (thalamus app --include
    # <spine.toml> once, then thalamus app).
    $savedPreference = $env:UV_PYTHON_PREFERENCE
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    try {
        Invoke-Native "uv could not install $($wheel.FullName)" $uv @('tool', 'install', '--force', '--python', '3.14', ($wheel.FullName + '[app]')) $installHint
        Say "installing Thalamus $thalamusVersion with uv"
        Invoke-Native "uv could not install $($thalamusWheel.FullName)" $uv @('tool', 'install', '--force', '--python', '3.14', $thalamusWheel.FullName) $thalamusHint
    } finally {
        $env:UV_PYTHON_PREFERENCE = $savedPreference
    }
    New-Shortcut $lnk $app $bin (Get-AppIcon $uv)

    Say 'starting Spine'
    Start-Process -FilePath $app -WorkingDirectory $bin

    Say "Spine $version and Thalamus $thalamusVersion are installed: the commands spine, spine-app and thalamus are in $bin"
    Say "shortcut: $lnk (start Spine from the Start menu)"
    Say "your data stay in the instance folder $(Get-InstanceDir)"
    if (-not (Test-OnPath $bin)) {
        Say "$bin is not on your PATH: to use spine, spine-app and thalamus in a terminal, run `"$uv`" tool update-shell in a Command Prompt and open a new one"
    }
}

# Never installs uv: without uv there is no uv environment to remove.
function Uninstall-Spine {
    $lnk = Get-ShortcutPath
    $uv = Find-Uv
    if ($uv) {
        $bin = Get-ToolBin $uv
        Stop-RunningApp (Join-Path $bin 'spine-app.exe') $bin $uv
        Stop-Thalamus $bin
        $tools = Invoke-Native 'uv tool list failed' $uv @('tool', 'list')
        if (@($tools) -match '^spine ') {
            Invoke-Native 'uv could not uninstall spine' $uv @('tool', 'uninstall', 'spine') 'If Windows reported a file in use, a run of Spine may still be going on: wait a few minutes (or sign out of Windows and in again) and run this script again.'
            Say 'removed Spine'
        }
        if (@($tools) -match '^thalamus ') {
            Invoke-Native 'uv could not uninstall thalamus' $uv @('tool', 'uninstall', 'thalamus') 'If Windows reported a file in use, Thalamus may still be running: quit it on its page or with Stop (Stoppen) on the overview of Spine (or sign out of Windows and in again) and run this script again.'
            Say 'removed Thalamus'
        }
    }
    if (Test-Path -LiteralPath $lnk) {
        Remove-Item -LiteralPath $lnk -Force
        Say "removed the shortcut $lnk"
    }
    Say "the instance folders $(Get-InstanceDir) and $(Get-InstanceDir 'thalamus') stay; delete them yourself if you no longer need your data"
}

if ($args.Count -gt 0) {
    Exit-BadArguments "unknown argument: $($args -join ' ')"
}
if ($Uninstall -and $Help) {
    Exit-BadArguments 'expected at most one of -Uninstall and -Help'
}
if ($Help) {
    Show-Usage
    exit 0
}
try {
    if ($Uninstall) {
        Uninstall-Spine
    } else {
        Install-Spine
    }
} catch {
    # An unexpected failure (Start-Process, the shortcut, a file that cannot be removed): one
    # line with the reason instead of a stack of PowerShell error records.
    Die $_.Exception.Message
}
exit 0
