@echo off
setlocal
cd /d "%~dp0"
title Start Al-Ahsa Investment Platform (Dev mode)
rem Workstation default: PostgreSQL, Redis and the API only. No worker, no scheduler, no syncs, no migrations.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\native\bootstrap.ps1" start --dev
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
  echo.
  echo Something needs attention. Details are in the logs folder shown above.
  pause
)
exit /b %RESULT%
