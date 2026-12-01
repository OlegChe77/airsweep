@echo off
rem Checks the bundled Python, creates a desktop shortcut and starts Airsweep.
rem All the logic is in start.ps1: cmd misreads batch files with non-ASCII text, so keep this file ASCII only.
powershell -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0start.ps1" %*
