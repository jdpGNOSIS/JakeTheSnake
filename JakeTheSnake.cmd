@echo off
title JakeTheSnake - Social Growth Assistant

echo.
echo   +----------------------------------------------+
echo   !           JakeTheSnake v2.0                   !
echo   !       Social Media Growth Assistant           !
echo   !    Browser Automation + Instagram API Follow   !
echo   +----------------------------------------------+
echo.

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

:: Load .env (skip comments and blank lines)
if exist ".env" (
    echo [INFO] Loading configuration from .env
    for /f "usebackq tokens=1,* delims==" %%a in (`findstr /v "^#" ".env" ^| findstr /r /c:"="`) do (
        set "%%a=%%b"
    )
)

echo [INFO] Checking Python...
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH.
    echo [INFO] Please install Python 3.9+ from https://python.org
    pause
    exit /b 1
)

python --version

echo [INFO] Installing dependencies...
pip install -q -r "%SCRIPT_DIR%requirements.txt"
if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    pause
    exit /b 1
)

:: Playwright browsers — install silently in background if missing
echo [INFO] Checking Playwright browsers...
python -c "import os; d=os.environ.get('LOCALAPPDATA','')+'\ms-playwright'; exit(0) if os.path.isdir(d) and any('chromium' in e.lower() for e in os.listdir(d)) else exit(1)" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Playwright Chromium not found — installing in background.
    start /b "" python -m playwright install chromium >"%SCRIPT_DIR%logs\playwright_install.log" 2>&1
) else (
    echo [INFO] Playwright Chromium detected.
)

:: Default port
if not defined JTS_PORT set JTS_PORT=5000

echo [INFO] Starting server on port %JTS_PORT%...
echo [INFO] Opening http://localhost:%JTS_PORT% in your browser...
echo.

:: Open browser and start server
start http://localhost:%JTS_PORT%
python "%SCRIPT_DIR%run.py"

echo.
echo [INFO] Server has stopped. Close this window or press any key to exit.
pause
