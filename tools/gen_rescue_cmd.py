#!/usr/bin/env python3
"""Build endpoint/NetworkDoctor-Rescue.cmd - ONE file for the pen drive that does the whole job.

Rakesh, 1 Dec: "provide me a single cmd which run and do everything at once". The PowerShell scripts are
carried inside the .cmd as base64 and written out at run time, using the same decode trick the 1-file agent
setup has used since 4.89 (certutil, on every Windows, no extra files). So the pen drive needs one file.

The order inside it is still the safe one - look, then show the plan, then ask once, then act - because the
alternative is a script that changes an office PC with nobody having seen what it found.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "desktop"))
import nd_deploy as DP  # noqa: E402

END = os.path.join(ROOT, "endpoint")
OUT = os.path.join(END, "NetworkDoctor-Rescue.cmd")

HEAD = r"""@echo off
REM ============================================================================================
REM  NETWORK DOCTOR - RESCUE.  One file. Copy it to a pen drive and double-click it.
REM
REM  It asks for administrator itself, then:
REM     1. looks at this PC and writes a report   (changes nothing)
REM     2. shows exactly what it would clean up   (changes nothing)
REM     3. asks you once, and only then cleans up (nothing deleted - files are quarantined,
REM                                                and an undo file says how to put them back)
REM     4. updates the Network Doctor agent on this PC
REM
REM  UNPLUG THE NETWORK CABLE BEFORE RUNNING IT on a PC you think is breached.
REM  Everything it writes lands next to this file on the pen drive.
REM ============================================================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - Rescue
cd /d "%~dp0"
REM %~dp0 ends with a backslash, and "...\" makes PowerShell treat the closing quote as escaped - the
REM argument is then mangled and the report has nowhere to go. Strip it once, use it everywhere.
set "ND_OUT=%~dp0"
if "%ND_OUT:~-1%"=="\" set "ND_OUT=%ND_OUT:~0,-1%"
set "ND_WORK=%TEMP%\nd-rescue"
if not exist "%ND_WORK%" mkdir "%ND_WORK%"
call :decode CHECK "%ND_WORK%\check.ps1"
call :decode FIX   "%ND_WORK%\fix.ps1"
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
echo   ============================================================
echo    STEP 1 of 4 - looking at this PC  (nothing is changed)
echo   ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\check.ps1" -OutDir "%ND_OUT%"

echo.
echo   ============================================================
echo    STEP 2 of 4 - what would be cleaned up  (nothing is changed)
echo   ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\fix.ps1" -WhatIf -OutDir "%ND_OUT%"

echo.
echo   ============================================================
echo    STEP 3 of 4 - cleaning up
echo   ============================================================
echo   Nothing is deleted. Anything found is MOVED to
echo   C:\ProgramData\NetworkDoctor\quarantine\, and an undo file is written
echo   next to this one saying how to put every change back.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\fix.ps1" -OutDir "%ND_OUT%"

echo.
echo   ============================================================
echo    STEP 4 of 4 - updating the Network Doctor agent
echo   ============================================================
set "ND=%ProgramData%\NetworkDoctor"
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
echo   The agent files are not on this pen drive and the IT share is not reachable - skipped.
:agentdone

del /q "%ND_WORK%\check.ps1" "%ND_WORK%\fix.ps1" >nul 2>&1
echo.
echo   ============================================================
echo    Done. The reports are here:
echo      %ND_OUT%
echo    Send them on, and keep this PC off the network until a full
echo    virus scan comes back clean.
echo   ============================================================
echo.
pause
exit /b 0
"""


def build():
    check = open(os.path.join(END, "nd-incident-check.ps1"), encoding="utf-8").read()
    fix = open(os.path.join(END, "nd-breach-fix.ps1"), encoding="utf-8").read()
    body = HEAD.replace("\n", "\r\n") + DP.decode_routine()
    body += DP.embed_payload({"CHECK": check, "FIX": fix})
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        f.write(body)
    return OUT, len(body)


if __name__ == "__main__":
    path, size = build()
    print("wrote", path, "%.0f KB" % (size / 1024.0))
