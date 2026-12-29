@echo off
setlocal EnableExtensions EnableDelayedExpansion
title Fix my PC
color 0B
mode con: cols=78 lines=22

set "ST=%ProgramData%\NetworkDoctor\fix-status.txt"
del "%ST%" >nul 2>&1

schtasks /Run /TN "NetworkDoctor Fix" >nul 2>&1
if errorlevel 1 (
    cls
    echo.
    echo    Could not start the repair. Please tell IT.
    echo.
    pause
    exit /b 1
)

set "LAST="
set "STEP=-"
set /a tries=0

:loop
set "LINE="
if exist "%ST%" set /p LINE=<"%ST%"
if not "%LINE%"=="" if not "%LINE%"=="%LAST%" (
    for /f "tokens=1,2,3,4 delims=|" %%a in ("%LINE%") do (
        if /I "%%a"=="DONE"    ( set "FREED=%%b" & set "NOTE=%%d" & if not "%%d"=="" echo    Note: %%d & goto done_ok )
        if /I "%%a"=="FAILED"  ( set "FREED=%%b" & goto done_fail )
        if /I "%%a"=="RUNNING" set "STEP=%%b"
    )
    set "LAST=%LINE%"
)
set /a tries+=1

cls
echo.
echo    Network Doctor is cleaning and optimising your PC.
echo    You can keep working - this runs in the background.
echo.
set /a secs=tries*5
set /a mins=secs/60
echo    Current step: !STEP!
echo    Elapsed:      !mins! min
echo.
echo    (A full Windows repair can take 15-20 minutes - that is normal.)
echo    Press CTRL+C to close this window; the repair keeps running.

rem 240 tries x 5s = 20 minutes - most fixes finish well under this
if %tries% GEQ 240 goto done_bg

timeout /t 5 /nobreak >nul 2>&1
goto loop

:done_ok
cls
echo.
echo    Done! Freed about %FREED% MB.
if not "%NOTE%"=="" echo    Note: %NOTE%
echo.
echo    This window closes in 10 seconds (press any key to close now).
timeout /t 10 >nul 2>&1
exit /b 0

:done_fail
cls
echo.
echo    Could not finish: %STEP%
echo    Please tell IT.
echo.
echo    This window closes in 15 seconds (press any key to close now).
timeout /t 15 >nul 2>&1
exit /b 1

:done_bg
cls
echo.
echo    Still working in the background - it is safe to close this window.
echo    The repair task will finish on its own and the status will update
echo    in Network Doctor.
echo.
timeout /t 15 >nul 2>&1
exit /b 0
