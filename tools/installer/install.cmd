@echo off
rem Installs, updates or uninstalls Spine: starts install.ps1 next to this file, passing on the
rem arguments (e.g. -Uninstall). A double-click on a .ps1 would open it in an editor, and the
rem execution policy would refuse a script from a download; Bypass applies to this run only.
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "rc=%ERRORLEVEL%"
rem The window of a double-click would close at once, before anyone could read the result.
pause
exit /b %rc%
