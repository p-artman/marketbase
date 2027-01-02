@echo off
setlocal
cd /d "%~dp0"

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv-integrations\Scripts\python.exe" set "PY=%~dp0..\.venv-integrations\Scripts\python.exe"
if not defined PY set "PY=python"

echo.
echo ========================================
echo   MarketBase Setup ^& Deploy Assistant
echo ========================================
echo.

"%PY%" "%~dp0run_setup_assistant.py" %*
if errorlevel 1 (
    echo.
    echo Setup assistant exited with an error. Press any key to close...
    pause
    exit /b 1
)
