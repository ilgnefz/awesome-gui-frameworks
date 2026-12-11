@echo off
rem Local preview launcher for Windows: double-click this file.
rem Serves this folder over HTTP (file:// blocks fetch of data/*.json) and rebuilds
rem data/frameworks.json automatically whenever data/languages or the icons change.
cd /d "%~dp0"
set "PORT=8000"
set "PY="

where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto found

where python >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto found

where python3 >nul 2>nul
if not errorlevel 1 set "PY=python3"
if defined PY goto found

echo.
echo Python 3 was not found in PATH.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
echo.
pause
exit /b 1

:found
echo Serving folder: %CD%
echo Address:        http://127.0.0.1:%PORT%/
echo The data is rebuilt automatically on every change - just refresh the page.
echo Close this window or press Ctrl+C to stop the server.
echo.
start "" "http://127.0.0.1:%PORT%/"
%PY% scripts\serve.py --port %PORT%
echo.
echo Server stopped.
pause >nul
