@echo off
REM Network Doctor - double-click PC diagnose. Elevates and runs the PS1 next to it.
REM Rakesh, 29 Dec 15:34: "i want my pc full diagnose now".
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - PC Diagnose
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-pc-diagnose.ps1"
exit /b
