@echo off
REM Network Doctor - install the PC agent (run as administrator, ONCE per PC).
REM After this, any user can double-click "Fix my PC" and it runs with full rights - no password, no prompt.
setlocal
REM ===== set this once to your IT PC's shared folder (the same one Network Doctor reads) =====
set "CENTRAL=\\RAKESH-IT\LeakLog"
REM ==========================================================================================
set DST=%ProgramData%\NetworkDoctor
if not exist "%DST%" mkdir "%DST%"
copy /Y "%~dp0networkdoctor-agent.ps1" "%DST%\networkdoctor-agent.ps1" >nul
copy /Y "%~dp0fix-launch.cmd"          "%DST%\fix-launch.cmd"          >nul
if exist "%~dp0disk-rescue.ps1" copy /Y "%~dp0disk-rescue.ps1" "%DST%\disk-rescue.ps1" >nul
if exist "%~dp0disk-rescue.cmd" copy /Y "%~dp0disk-rescue.cmd" "%DST%\disk-rescue.cmd" >nul

REM Stop whatever is already running before the new copy starts, so an old agent cannot keep working in the
REM background while this one installs (an agent before 2.0.0 could repeat its weekly tidy-up every 30 min
REM and pin the CPU; this makes the upgrade immediate instead of waiting for it to notice).
schtasks /End /TN "NetworkDoctor Agent" >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*networkdoctor-agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
REM Remember the share in a config file so a silent self-update never resets it.
> "%DST%\central.txt" echo %CENTRAL%
set PSF=-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%DST%\networkdoctor-agent.ps1"

REM Background watch (USB + which app uses the network), as SYSTEM so it has full rights for every user.
schtasks /Create /TN "NetworkDoctor Agent" /TR "powershell %PSF% -Mode background" /SC ONLOGON /RU SYSTEM /RL HIGHEST /F >nul

REM The "Fix my PC" job: runs as SYSTEM (elevated, no password). Triggered on demand by the Desktop button.
schtasks /Create /TN "NetworkDoctor Fix" /TR "powershell %PSF% -Mode fix" /SC ONCE /ST 00:00 /RU SYSTEM /RL HIGHEST /F >nul

REM Let ordinary users start the Fix job (read + execute), while only admins/SYSTEM can change it.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$s=New-Object -ComObject Schedule.Service;$s.Connect();$t=$s.GetFolder('\').GetTask('NetworkDoctor Fix');" ^
 "$t.SetSecurityDescriptor('D:(A;;GA;;;BA)(A;;GA;;;SY)(A;;GRGX;;;AU)',0)" >nul 2>&1

REM One Desktop button for everyone.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('CommonDesktopDirectory')+'\Fix my PC.lnk');" ^
 "$s.TargetPath='%DST%\fix-launch.cmd';$s.IconLocation='shell32.dll,222';$s.WindowStyle=7;" ^
 "$s.Description='Clean and speed up this PC';$s.Save()" >nul 2>&1

REM A second Desktop button for the disk tool, when it was copied along.
if exist "%DST%\disk-rescue.cmd" powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('CommonDesktopDirectory')+'\Disk Rescue.lnk');" ^
 "$s.TargetPath='%DST%\disk-rescue.cmd';$s.IconLocation='shell32.dll,8';" ^
 "$s.Description='A disk that died mid-format, shows as RAW, or has vanished';$s.Save()" >nul 2>&1

echo Done. "Fix my PC" is on the Desktop - any user can run it with full rights, no password.
echo Starting the background watch now...
start "" /min powershell %PSF% -Mode background
pause
