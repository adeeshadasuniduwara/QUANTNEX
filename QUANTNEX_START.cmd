@echo off
setlocal EnableExtensions EnableDelayedExpansion
title QUANTNEX Start
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem One-click start: never opens a second copy if QUANTNEX is already running.
set "STATUS=000"
for /f %%C in ('curl -s -o NUL -w "%%{http_code}" --max-time 3 http://127.0.0.1:5500/ 2^>NUL') do set "STATUS=%%C"
if "!STATUS!"=="200" (
  echo QUANTNEX is already running. Opening the dashboard.
  start "" "http://127.0.0.1:5500/"
  goto end
)

echo Checking Python 3.11+ ...
call "%~dp0scripts\ensure_python.cmd"
if errorlevel 1 (
  echo.
  echo ERROR: Python 3.11 or newer is required. Install it from python.org and run this again.
  goto failed
)

echo Starting QUANTNEX backend and web in this window (close it to stop QUANTNEX).
%QUANTNEX_PYTHON% -u run_quantnex_services.py
if errorlevel 1 goto failed
goto end

:failed
echo.
echo QUANTNEX did not start. The error is shown above.
if not defined QUANTNEX_NO_PAUSE pause
exit /b 1

:end
endlocal
exit /b 0
