@echo off
setlocal
title BriefReady
cd /d "%~dp0"
echo ==============================
echo   BriefReady - starting up
echo ==============================
echo.

rem --- 1. Python 3.10+ ---
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto :nopython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" 2>nul
if errorlevel 1 goto :oldpython

rem --- 2. virtual environment ---
if exist ".venv\Scripts\python.exe" goto :haveenv
echo Creating virtual environment (first run only)...
%PY% -m venv .venv
if errorlevel 1 goto :fail
:haveenv
set "VPY=%~dp0.venv\Scripts\python.exe"

rem --- 3. install packages (first run, or when requirements change) ---
fc /b backend\requirements.txt .venv\requirements.installed >nul 2>nul
if not errorlevel 1 goto :ready
echo Installing packages (first run takes 1-2 minutes)...
"%VPY%" -m pip install --disable-pip-version-check -r backend\requirements.txt
if errorlevel 1 goto :pipfail
copy /y backend\requirements.txt .venv\requirements.installed >nul

:ready
rem --- 4. start (creates backend\.env, asks for a Gemini key if missing, opens the browser) ---
"%VPY%" run_dev.py
echo.
echo BriefReady has stopped.
pause
exit /b 0

:nopython
echo Python was not found. Install Python 3.10 or newer from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" in the installer. Then double-click this file again.
goto :fail
:oldpython
echo Your Python is too old. BriefReady needs Python 3.10 or newer: https://www.python.org/downloads/
goto :fail
:pipfail
echo Package installation failed. Check your internet connection and try again.
goto :fail
:fail
echo.
pause
exit /b 1
