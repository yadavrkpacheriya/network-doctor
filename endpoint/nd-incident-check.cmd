@echo off
REM Network Doctor - Incident check. Put this and nd-incident-check.ps1 on a pen drive and double-click this.
REM It only LOOKS - nothing on the PC is changed - and writes incident-<PC>-<date>.txt next to itself.
REM Unplug the network cable before running it.
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - Incident check
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-incident-check.ps1"
echo.
pause
