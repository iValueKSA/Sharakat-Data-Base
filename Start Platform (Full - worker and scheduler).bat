@echo off
setlocal
cd /d "%~dp0"
title Start Al-Ahsa Investment Platform (FULL mode - worker and scheduler)
rem Full mode: worker and scheduler included. Background syncs WILL run.
echo ================================================================
echo  WARNING: FULL MODE starts the Celery worker AND the scheduler.
echo  The scheduler syncs every due source in the background and
echo  writes to this computer's platform database. Use it only when
echo  that is intended; the normal launcher is "Start Platform.bat".
echo ================================================================
set /p "CONFIRM=Type FULL and press Enter to continue (anything else cancels): "
if /i not "%CONFIRM%"=="FULL" (
  echo Cancelled. Nothing was started.
  exit /b 1
)
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\native\bootstrap.ps1" start
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
  echo.
  echo Something needs attention. Details are in the logs folder shown above.
  pause
)
exit /b %RESULT%
