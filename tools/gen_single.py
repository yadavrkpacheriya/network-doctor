#!/usr/bin/env python3
"""Build endpoint/NetworkDoctor.cmd - ONE file, nothing packed, nothing encoded.

Rakesh asked four times for a single file. The earlier single file carried its scripts as base64 and
unpacked them with certutil, which Sophos blocks - rightly, since that is how malware unpacks payloads.

This is a batch/PowerShell hybrid instead: cmd.exe reads the first lines and hands the whole file to
PowerShell, which sees those same lines as a comment. Every line of every script is plain readable text in
the file, so an endpoint product can scan all of it before it runs. Nothing is hidden; it is simply one
file instead of seven.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
END = os.path.join(ROOT, "endpoint")
OUT = os.path.join(END, "NetworkDoctor.cmd")

HEADER = r"""<# : --- this block is batch to cmd.exe and a comment to PowerShell ---
@echo off
net session >nul 2>&1
if %errorlevel% neq 0 (
    REM carry /auto across the administrator prompt; without this it was silently dropped
    if "%~1"=="" (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    ) else (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%~1' -Verb RunAs"
    )
    exit /b
)
title Network Doctor
cd /d "%~dp0"
set "NDMODE=%~1"
if not "%NDMODE%"=="" goto :gotmode
REM Double-clicked with nothing typed: go unattended unless somebody says otherwise within 10 seconds.
REM That is the difference between walking 23 PCs and standing at each one (Rakesh, 1 Dec).
echo.
echo    Unattended run starts in 10 seconds.
echo    It removes only what is certain - a random-named folder, a program whose file was deleted
echo    while it is still running, and whatever points into one of those. Anything else is reported
echo    and LEFT ALONE for you to look at later.
echo.
choice /C AS /T 10 /D A /N /M "   [A] start unattended (default)   [S] stop and ask me before removing : "
if errorlevel 2 (set "NDMODE=") else (set "NDMODE=/auto")
echo.
:gotmode
powershell -NoProfile -ExecutionPolicy Bypass -Command "& ([ScriptBlock]::Create((Get-Content -Raw -LiteralPath '%~f0')))" "%~dp0" "%NDMODE%"
echo.
if /I "%NDMODE%"=="/auto" exit /b 0
pause
exit /b 0
#>
# ===================================================================================================
#  NETWORK DOCTOR - one file, everything.
#
#  Double-click it. It asks for administrator itself, then:
#
#  Just double-click it: it starts unattended by itself after 10 seconds, so you can walk to the
#  next PC. Press S in that window if you would rather be asked before anything is removed.
#  - no question to answer, no key to press at the end. In /auto it removes LESS than a person would
#    approve: only a random-named folder, a program whose file was deleted while it is still running, and
#    the tasks, services and run keys that point into one of those. Anything else is reported and left.
#
#     1 EVIDENCE  - the agent's own connection logs and this PC's traces     (changes nothing)
#     2 CHECK     - what is on this PC, with a verdict on each program       (changes nothing)
#     3 PLAN      - exactly what would be removed                            (changes nothing)
#     4 REMOVE    - asks you to type YES. Nothing deleted; quarantined, undoable
#     5 AGENT     - installs the Network Doctor agent if this PC has none, or updates it
#
#  Everything lands in ONE file beside this one: NetworkDoctor-<PCNAME>.txt, added to on every run.
#  On a PC you think is breached: unplug the network cable first, leave the PC switched on.
# ===================================================================================================
param([string]$Here = "", [string]$Mode = "")
# /auto - for walking a room full of PCs: no question, no key to press at the end. It removes LESS than a
# person would approve: only a random-named folder, a program whose file was deleted while it runs, and
# whatever points into one of those. Everything else is reported and left alone.
$auto = ($Mode -eq "/auto")
if (-not $Here) { $Here = $PSScriptRoot }
if (-not $Here) { $Here = (Get-Location).Path }
$Here = $Here.TrimEnd('\')
$work = Join-Path $env:TEMP "nd-one"
New-Item -ItemType Directory -Force -Path $work | Out-Null

"""

FOOTER = r"""
# ---------------------------------------------------------------------------- write them out and run them
$parts = @{ "evidence.ps1" = $NdEvidence; "check.ps1" = $NdCheck; "fix.ps1" = $NdFix }
foreach ($k in $parts.Keys) {
    Set-Content -LiteralPath (Join-Path $work $k) -Value $parts[$k] -Encoding UTF8
}
# whichever PowerShell is actually on this machine - Windows PowerShell normally, pwsh if that is all
# there is. Hard-coding "powershell" meant the steps silently ran nothing where it does not exist.
$psExe = (Get-Command powershell -ErrorAction SilentlyContinue).Source
if (-not $psExe) { $psExe = (Get-Command pwsh -ErrorAction SilentlyContinue).Source }
function Run($file, $extra) {
    $a = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $work $file), "-OutDir", $Here)
    if ($extra) { $a += $extra }
    & $psExe @a
}
function Banner($n, $t) {
    Write-Host ""
    Write-Host ("  " + ("=" * 58)) -ForegroundColor DarkGray
    Write-Host ("   STEP $n of 5 - $t") -ForegroundColor Cyan
    Write-Host ("  " + ("=" * 58)) -ForegroundColor DarkGray
}

Banner 1 "EVIDENCE   (nothing is changed)"; Run "evidence.ps1"
Banner 2 "CHECK      (nothing is changed)"; Run "check.ps1"
Banner 3 "PLAN       (nothing is changed)"; Run "fix.ps1" "-WhatIf"
Banner 4 $(if ($auto) { "REMOVE  (unattended - only what is certain)" } else { "REMOVE" })
Write-Host "  Nothing is deleted. Anything found is MOVED to C:\ProgramData\NetworkDoctor\quarantine\,"
Write-Host "  and an undo file is written beside this one with the command to reverse every change."
Run "fix.ps1" $(if ($auto) { "-Yes" } else { $null })

Banner 5 "AGENT"
$nd = Join-Path $env:ProgramData "NetworkDoctor"
schtasks /Query /TN "NetworkDoctor Agent" 2>$null | Out-Null
$have = ($LASTEXITCODE -eq 0)
$src = Join-Path $Here "networkdoctor-agent.ps1"
if (-not (Test-Path $src)) { $src = "\\RAKESH-IT\LeakLog\agent-dist\networkdoctor-agent.ps1" }
if (-not $have) {
    $inst = Join-Path $Here "install-agent.cmd"
    if (Test-Path $inst) {
        Write-Host "  No agent on this PC yet - installing it (adds the 'Fix my PC' button)." -ForegroundColor Yellow
        & cmd /c "`"$inst`"" "<nul"
    } else {
        Write-Host "  This PC has no agent, and install-agent.cmd is not beside this file - skipped." -ForegroundColor Yellow
    }
} elseif (Test-Path $src) {
    schtasks /End /TN "NetworkDoctor Agent" 2>$null | Out-Null
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*networkdoctor-agent.ps1*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $nd | Out-Null
    Copy-Item -LiteralPath $src -Destination (Join-Path $nd "networkdoctor-agent.ps1") -Force
    schtasks /Run /TN "NetworkDoctor Agent" 2>$null | Out-Null
    Write-Host ("  " + (Select-String '\$AgentVersion = ' (Join-Path $nd "networkdoctor-agent.ps1") |
                        Select-Object -First 1).Line) -ForegroundColor Green
} else {
    Write-Host "  The agent file is not beside this one and the share is not reachable - skipped." -ForegroundColor Yellow
}

Remove-Item -LiteralPath (Join-Path $work "*.ps1") -Force -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "  ============================================================" -ForegroundColor DarkGray
Write-Host ("   Done. ONE file to send:  " + (Join-Path $Here ("NetworkDoctor-" + $env:COMPUTERNAME + ".txt"))) -ForegroundColor Green
Write-Host "  ============================================================" -ForegroundColor DarkGray
"""


def build():
    def here_string(var, name):
        body = open(os.path.join(END, name), encoding="utf-8").read()
        assert "\n'@" not in body, name    # would end the here-string early
        return "$%s = @'\n%s\n'@\n\n" % (var, body)

    text = HEADER
    text += here_string("NdEvidence", "nd-evidence.ps1")
    text += here_string("NdCheck", "nd-incident-check.ps1")
    text += here_string("NdFix", "nd-breach-fix.ps1")
    text += FOOTER
    with open(OUT, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
    return OUT, len(text)


if __name__ == "__main__":
    p, n = build()
    print("wrote", p, "%.0f KB" % (n / 1024.0))
