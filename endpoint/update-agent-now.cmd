@echo off
REM Network Doctor - update THIS PC's agent now, without waiting for it to notice.
REM Needs the IT share to be reachable. Run as administrator (it asks by itself).
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Network Doctor - update agent
set "ND=%ProgramData%\NetworkDoctor"
set "SRC=\\RAKESH-IT\LeakLog\agent-dist"
if exist "%~dp0networkdoctor-agent.ps1" set "SRC=%~dp0"
echo Taking the agent from: %SRC%
schtasks /End /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*networkdoctor-agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
copy /Y "%SRC%\networkdoctor-agent.ps1" "%ND%\networkdoctor-agent.ps1" >nul
if exist "%SRC%\fix-launch.cmd"   copy /Y "%SRC%\fix-launch.cmd"   "%ND%\fix-launch.cmd"   >nul
if exist "%SRC%\disk-rescue.ps1"  copy /Y "%SRC%\disk-rescue.ps1"  "%ND%\disk-rescue.ps1"  >nul
if exist "%SRC%\disk-rescue.cmd"  copy /Y "%SRC%\disk-rescue.cmd"  "%ND%\disk-rescue.cmd"  >nul
schtasks /Run /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -Command "(Select-String '\$AgentVersion = ' '%ND%\networkdoctor-agent.ps1' | Select-Object -First 1).Line"
echo.
echo If the line above says 2.1.0 (or newer), this PC is up to date.
pause
