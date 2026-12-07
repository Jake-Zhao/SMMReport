@echo off
rem ============================================================
rem  Lithium Daily Report - one-click setup (Windows)
rem
rem  Usage:
rem    setup.bat                 install deps + chromium
rem    setup.bat --no-browser    skip chromium (saves ~150MB)
rem
rem  NOTE: this file is intentionally ASCII-only so it runs
rem  correctly under any console codepage without garbled text.
rem ============================================================
setlocal
cd /d "%~dp0"

set PY=python
where python >nul 2>nul
if errorlevel 1 (
    set PY=py -3
    where py >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python not found in PATH.
        echo         Install Python 3.9+ from https://www.python.org/downloads/
        echo         Make sure you tick "Add Python to PATH".
        pause
        exit /b 1
    )
)

echo === Using interpreter: %PY% ===
%PY% --version

echo.
echo === Installing Python dependencies ===
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt

if /I "%~1"=="--no-browser" goto :skip_browser

echo.
echo === Installing chromium for render self-check (~150MB) ===
%PY% -m playwright install chromium
goto :done

:skip_browser
echo.
echo === Skipped chromium installation ===
echo To enable render self-check later, run:
echo     %PY% -m playwright install chromium

:done
echo.
echo === Setup finished ===
echo Run the daily report:  %PY% scripts\run_daily.py
echo Output:                .\data\lithium_daily_report.html
pause
