#!/usr/bin/env python3
"""Build endpoint/NetworkDoctor-All.cmd - the one file to run on every PC.

Rakesh, 1 Dec: "a single file that can do everything with evidence etc so that now I can run directly on
second pc and everything remove and found at once".

It carries all three scripts inside it and runs them in the order that keeps the evidence:
    1 evidence   (read-only)  - the dated record from the agent's own logs, and what is on this PC
    2 check      (read-only)  - where anything could be hiding, and why the anti-virus missed it
    3 plan       (read-only)  - exactly what would be removed
    4 remove     (one YES)    - nothing deleted; quarantined, with an undo file
    5 agent      - bring this PC's Network Doctor agent up to date
On a clean PC steps 3-4 find nothing and say so, so it is safe to run everywhere.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "desktop"))
import nd_deploy as DP  # noqa: E402

END = os.path.join(ROOT, "endpoint")
OUT = os.path.join(END, "NetworkDoctor-All.cmd")

HEAD = r"""@echo off
REM ==================================================================================================
REM  NETWORK DOCTOR - ALL IN ONE.  Copy this one file to a pen drive and double-click it on any PC.
REM
REM  It asks for administrator itself, then, in this order:
REM     1 EVIDENCE  - reads the agent's own connection logs and this PC's traces   (changes nothing)
REM     2 CHECK     - where something could be hiding, and why the anti-virus missed it (changes nothing)
REM     3 PLAN      - exactly what it would remove                                  (changes nothing)
REM     4 REMOVE    - asks you to type YES. Nothing is deleted: everything found is moved to
REM                   C:\ProgramData\NetworkDoctor\quarantine\, with an undo file written beside this one
REM     5 AGENT     - updates this PC's Network Doctor agent
REM
REM  On a PC with nothing wrong, steps 3 and 4 find nothing and say so. Safe to run on every PC.
REM  On a PC you think is breached: UNPLUG THE NETWORK CABLE FIRST and leave the PC switched on.
REM
REM  Everything it writes lands next to this file. Send those files on.
REM ==================================================================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - All in one
cd /d "%~dp0"
REM %~dp0 ends with a backslash, and "...\" makes PowerShell read the closing quote as escaped.
set "ND_OUT=%~dp0"
if "%ND_OUT:~-1%"=="\" set "ND_OUT=%ND_OUT:~0,-1%"
set "ND_WORK=%TEMP%\nd-all"
if not exist "%ND_WORK%" mkdir "%ND_WORK%"
call :decode EVID  "%ND_WORK%\evidence.ps1"
call :decode CHECK "%ND_WORK%\check.ps1"
call :decode FIX   "%ND_WORK%\fix.ps1"
if not exist "%ND_WORK%\evidence.ps1" goto :nodecode
if not exist "%ND_WORK%\check.ps1" goto :nodecode
if not exist "%ND_WORK%\fix.ps1" goto :nodecode
goto :decoded
:nodecode
echo.
echo   COULD NOT UNPACK THE TOOLS ON THIS PC.
echo   This file carries its PowerShell inside itself and unpacks it with certutil, which is
echo   part of Windows. If certutil is missing or blocked by policy here, nothing can run.
echo   Tell Rakesh which PC this is - there is a separate 2-file version for exactly this case.
echo.
pause
exit /b 1
:decoded

echo.
echo   ==========================================================
echo    STEP 1 of 5 - EVIDENCE   (nothing is changed)
echo   ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\evidence.ps1" -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 2 of 5 - CHECK      (nothing is changed)
echo   ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\check.ps1" -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 3 of 5 - PLAN       (nothing is changed)
echo   ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\fix.ps1" -WhatIf -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 4 of 5 - REMOVE
echo   ==========================================================
echo   Nothing is deleted. Anything found is MOVED to
echo   C:\ProgramData\NetworkDoctor\quarantine\, and an undo file is written
echo   beside this one with the command to reverse every change.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\fix.ps1" -OutDir "%ND_OUT%"

echo.
echo   ==========================================================
echo    STEP 5 of 5 - AGENT
echo   ==========================================================
set "ND=%ProgramData%\NetworkDoctor"
schtasks /Query /TN "NetworkDoctor Agent" >nul 2>&1
if %errorlevel% equ 0 goto :agentupdate
if not exist "%~dp0install-agent.cmd" goto :noinstaller
echo   No agent on this PC yet - installing it (this adds the "Fix my PC" button to the Desktop).
call "%~dp0install-agent.cmd" </nul
goto :agentdone
:noinstaller
echo   This PC has no Network Doctor agent, and install-agent.cmd is not in this folder.
echo   Copy install-agent.cmd and networkdoctor-agent.ps1 beside this file and run it again.
goto :agentdone
:agentupdate
set "SRC=\\RAKESH-IT\LeakLog\agent-dist"
if exist "%~dp0networkdoctor-agent.ps1" set "SRC=%~dp0"
if not exist "%SRC%\networkdoctor-agent.ps1" goto :noagent
if not exist "%ND%" mkdir "%ND%"
schtasks /End /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*networkdoctor-agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
copy /Y "%SRC%\networkdoctor-agent.ps1" "%ND%\networkdoctor-agent.ps1" >nul
if exist "%SRC%\fix-launch.cmd"  copy /Y "%SRC%\fix-launch.cmd"  "%ND%\fix-launch.cmd"  >nul
if exist "%SRC%\disk-rescue.ps1" copy /Y "%SRC%\disk-rescue.ps1" "%ND%\disk-rescue.ps1" >nul
if exist "%SRC%\disk-rescue.cmd" copy /Y "%SRC%\disk-rescue.cmd" "%ND%\disk-rescue.cmd" >nul
schtasks /Run /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "(Select-String '\$AgentVersion = ' '%ND%\networkdoctor-agent.ps1' ^| Select-Object -First 1).Line"
goto :agentdone
:noagent
echo   The agent files are not beside this one and the IT share is not reachable - skipped.
:agentdone
:noagent
echo   The agent files are not beside this one and the IT share is not reachable - skipped.
:agentdone

del /q "%ND_WORK%\evidence.ps1" "%ND_WORK%\check.ps1" "%ND_WORK%\fix.ps1" >nul 2>&1
echo.
echo   ==========================================================
echo    Done. Every report is here:
echo      %ND_OUT%
echo    ONE file per PC: NetworkDoctor-%COMPUTERNAME%.txt - send that.
echo   ==========================================================
echo.
pause
exit /b 0
"""


def build():
    def read(n):
        return open(os.path.join(END, n), encoding="utf-8").read()
    body = HEAD.replace("\n", "\r\n") + DP.decode_routine()
    body += DP.embed_payload({"EVID": read("nd-evidence.ps1"),
                              "CHECK": read("nd-incident-check.ps1"),
                              "FIX": read("nd-breach-fix.ps1")})
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        f.write(body)
    return OUT, len(body)


if __name__ == "__main__":
    path, size = build()
    print("wrote", path, "%.0f KB" % (size / 1024.0))
