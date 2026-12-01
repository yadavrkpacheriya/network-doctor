@echo off
REM Network Doctor - Breach fix. Run nd-incident-check.cmd FIRST, then this one.
REM It blocks the intruder's connections, stops it, removes what restarts it and MOVES its files to
REM quarantine - nothing is deleted, and it writes an undo file. It asks before changing anything.
REM Add  /plan  to see what it would do without changing a thing.
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
    exit /b
)
title Network Doctor - Breach fix
cd /d "%~dp0"
if /I "%~1"=="/plan" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-breach-fix.ps1" -WhatIf
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-breach-fix.ps1"
)
echo.
pause
