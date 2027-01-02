@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "NO_PAUSE=0"
if defined CI set "NO_PAUSE=1"
if defined SETUP_ASSISTANT_NO_PAUSE set "NO_PAUSE=1"
for %%A in (%*) do (
    if /i "%%~A"=="--check-only" set "NO_PAUSE=1"
    if /i "%%~A"=="--no-pause" set "NO_PAUSE=1"
    if /i "%%~A"=="--help" set "NO_PAUSE=1"
    if /i "%%~A"=="-h" set "NO_PAUSE=1"
)

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv-integrations\Scripts\python.exe" set "PY=%~dp0..\.venv-integrations\Scripts\python.exe"
if not defined PY set "PY=python"

where "%PY%" >nul 2>nul
if errorlevel 1 (
    if not exist "%PY%" (
        echo [ERROR] Python executable not found: %PY%
        echo Please install Python 3.12+ or create a .venv virtual environment.
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
)

echo.
echo ========================================
echo   MarketBase Tools Hub ^& Setup Assistant
echo ========================================
echo.

"%PY%" "%~dp0run_setup_assistant.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Setup assistant exited with code %EXIT_CODE%.
    if "%NO_PAUSE%"=="0" (
        "%PY%" -c "import sys; raise SystemExit(0 if sys.stdin and sys.stdin.isatty() else 1)" >nul 2>nul
        if not errorlevel 1 (
            echo Press any key to close...
            pause
        )
    )
    exit /b %EXIT_CODE%
)
exit /b 0
