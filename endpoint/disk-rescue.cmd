@echo off
REM Network Doctor - Disk Rescue. Put this and disk-rescue.ps1 on a pen drive and double-click this file.
REM It asks for Administrator itself; the disk cannot be read or repaired without it.
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - Disk Rescue
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0disk-rescue.ps1"
echo.
pause
