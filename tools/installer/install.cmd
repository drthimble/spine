@echo off
rem Installs, updates or uninstalls Spine: starts install.ps1 next to this file, passing on the
rem arguments (e.g. -Uninstall). A double-click on a .ps1 would open it in an editor, and the
rem execution policy would refuse a script from a download; Bypass applies to this run only.
setlocal
rem Opened from inside the zip, Windows extracts this file alone, to a temporary folder.
if not exist "%~dp0install.ps1" (
    echo install.cmd: install.ps1 is not next to this file: extract the whole zip first, then run install.cmd in the extracted folder.
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "rc=%ERRORLEVEL%"
rem The window of a double-click would close at once, before anyone could read the result.
pause
exit /b %rc%
