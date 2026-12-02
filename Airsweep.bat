@echo off
rem Checks the bundled Python, creates a desktop shortcut and starts Airsweep.
rem All the logic is in start.ps1: cmd misreads batch files with non-ASCII text, so keep this file ASCII only.
rem Files from a downloaded ZIP carry the Zone.Identifier mark (internet): RemoteSigned refuses unsigned .ps1 with it
rem ("is not digitally signed") and the window just blinks. Unblock-File is the standard way to remove that mark;
rem it is a cmdlet, not a script, so it runs under any policy. Only the program's own .ps1 files are touched.
set "AIRSWEEP_DIR=%~dp0"
powershell -NoProfile -Command "Get-ChildItem -LiteralPath $env:AIRSWEEP_DIR -Filter *.ps1 -Recurse | Unblock-File"
powershell -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0start.ps1" %*
