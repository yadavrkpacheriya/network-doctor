#!/usr/bin/env python3
"""Build endpoint/NetworkDoctor-Evidence.cmd - one file for the pen drive that gathers all the evidence.

Rakesh, 1 Dec: "which can get everything at once and make a file at same folder which I can share with you".
Same embedding as the rescue file: the PowerShell is carried inside as base64 and decoded at run time, so
the pen drive needs one file and nothing else.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "desktop"))
import nd_deploy as DP  # noqa: E402

END = os.path.join(ROOT, "endpoint")
OUT = os.path.join(END, "NetworkDoctor-Evidence.cmd")

HEAD = r"""@echo off
REM ============================================================================================
REM  NETWORK DOCTOR - EVIDENCE.  One file. Copy to a pen drive and double-click it.
REM
REM  It READS ONLY - nothing on any PC or in the share is changed - and writes ONE file,
REM  evidence-<PC>-<date>.txt, right next to this one. Send that file on.
REM
REM  Run it on the IT PC to get the full connection history from the share, or on the affected
REM  PC to get the local traces. It works on either and says what it could not reach.
REM
REM  Optional: drag the share path in, e.g.   NetworkDoctor-Evidence.cmd \\RAKESH-IT\LeakLog
REM ============================================================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
    exit /b
)
title Network Doctor - Evidence
cd /d "%~dp0"
REM %~dp0 ends with a backslash, and "...\" makes PowerShell read the closing quote as escaped.
set "ND_OUT=%~dp0"
if "%ND_OUT:~-1%"=="\" set "ND_OUT=%ND_OUT:~0,-1%"
set "ND_WORK=%TEMP%\nd-evidence"
if not exist "%ND_WORK%" mkdir "%ND_WORK%"
call :decode EVID "%ND_WORK%\evidence.ps1"
if not exist "%ND_WORK%\evidence.ps1" goto :nodecode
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
powershell -NoProfile -ExecutionPolicy Bypass -File "%ND_WORK%\evidence.ps1" -OutDir "%ND_OUT%" -Share "%~1"
del /q "%ND_WORK%\evidence.ps1" >nul 2>&1
echo.
echo   The report is here:
echo     %ND_OUT%
echo.
pause
exit /b 0
"""


def build():
    ps = open(os.path.join(END, "nd-evidence.ps1"), encoding="utf-8").read()
    body = HEAD.replace("\n", "\r\n") + DP.decode_routine() + DP.embed_payload({"EVID": ps})
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        f.write(body)
    return OUT, len(body)


if __name__ == "__main__":
    path, size = build()
    print("wrote", path, "%.0f KB" % (size / 1024.0))
