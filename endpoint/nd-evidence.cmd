@echo off
REM Network Doctor - Evidence. Plain two-file version: this and nd-evidence.ps1, both visible on disk.
REM Nothing is packed inside it, so an endpoint product can scan the script normally before it runs.
REM Optional: pass the share path, e.g.  nd-evidence.cmd \\RAKESH-IT\LeakLog
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
    exit /b
)
title Network Doctor - Evidence
cd /d "%~dp0"
set "ND_OUT=%~dp0"
if "%ND_OUT:~-1%"=="\" set "ND_OUT=%ND_OUT:~0,-1%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-evidence.ps1" -OutDir "%ND_OUT%" -Share "%~1"
echo.
pause
