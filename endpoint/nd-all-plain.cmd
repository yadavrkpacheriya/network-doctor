@echo off
REM ============================================================================================
REM  NETWORK DOCTOR - ALL IN ONE, PLAIN VERSION.
REM
REM  Same five steps as NetworkDoctor-All.cmd, but nothing is packed inside this file. It simply
REM  runs the three .ps1 files that sit beside it, so your anti-virus can read and check every
REM  one of them before it runs - which is how it should be on a protected PC.
REM
REM  Copy these FOUR files into one folder on the pen drive:
REM     nd-all-plain.cmd        nd-evidence.ps1        nd-incident-check.ps1   nd-breach-fix.ps1
REM  (and networkdoctor-agent.ps1 too, if you want step 5 to update the agent)
REM ============================================================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - All in one (plain)
cd /d "%~dp0"
set "ND_OUT=%~dp0"
if "%ND_OUT:~-1%"=="\" set "ND_OUT=%ND_OUT:~0,-1%"
for %%F in (nd-evidence.ps1 nd-incident-check.ps1 nd-breach-fix.ps1) do if not exist "%~dp0%%F" goto :missing

echo.
echo   ==========================================================
echo    STEP 1 of 5 - EVIDENCE   (nothing is changed)
echo   ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-evidence.ps1" -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 2 of 5 - CHECK      (nothing is changed)
echo   ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-incident-check.ps1" -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 3 of 5 - PLAN       (nothing is changed)
echo   ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-breach-fix.ps1" -WhatIf -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 4 of 5 - REMOVE
echo   ==========================================================
echo   Nothing is deleted. Anything found is MOVED to
echo   C:\ProgramData\NetworkDoctor\quarantine\, with an undo file beside this one.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nd-breach-fix.ps1" -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 5 of 5 - AGENT
echo   ==========================================================
set "ND=%ProgramData%\NetworkDoctor"
schtasks /Query /TN "NetworkDoctor Agent" >nul 2>&1
if %errorlevel% equ 0 goto :agentupdate

REM No agent on this PC. Install it properly - tasks, the "Fix my PC" button, the share - rather than
REM copying a file next to nothing. install-agent.cmd does all of that and is the tested path.
if not exist "%~dp0install-agent.cmd" goto :noinstaller
echo   No agent on this PC yet - installing it (this adds the "Fix my PC" button to the Desktop).
call "%~dp0install-agent.cmd" </nul
goto :agentdone
:noinstaller
echo   This PC has no Network Doctor agent, and install-agent.cmd is not in this folder.
echo   Copy install-agent.cmd and networkdoctor-agent.ps1 here and run this again.
goto :agentdone

:agentupdate
if not exist "%~dp0networkdoctor-agent.ps1" goto :noagent
if not exist "%ND%" mkdir "%ND%"
schtasks /End /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*networkdoctor-agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
copy /Y "%~dp0networkdoctor-agent.ps1" "%ND%\networkdoctor-agent.ps1" >nul
if exist "%~dp0fix-launch.cmd" copy /Y "%~dp0fix-launch.cmd" "%ND%\fix-launch.cmd" >nul
schtasks /Run /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "(Select-String '\$AgentVersion = ' '%ND%\networkdoctor-agent.ps1' ^| Select-Object -First 1).Line"
goto :agentdone
:noagent
echo   networkdoctor-agent.ps1 is not in this folder - agent update skipped.
:agentdone
:noagent
echo   networkdoctor-agent.ps1 is not in this folder - agent update skipped.
:agentdone

echo.
echo   ==========================================================
echo    Done. Every report is here:
echo      %ND_OUT%
echo   ==========================================================
echo.
pause
exit /b 0

:missing
echo.
echo   A .ps1 file is missing from this folder. All four must be together:
echo      nd-all-plain.cmd   nd-evidence.ps1   nd-incident-check.ps1   nd-breach-fix.ps1
echo.
pause
exit /b 1
