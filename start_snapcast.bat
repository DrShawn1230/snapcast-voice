@echo off
setlocal
cd /d "%~dp0"
if exist "local.env.bat" call "local.env.bat"

REM Fast-path: already configured environment
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "snapcast_app.py"
    exit /b 0
)
if exist "venv\Scripts\python.exe" (
    start "" "venv\Scripts\python.exe" "snapcast_app.py"
    exit /b 0
)
if defined SNAPCAST_PYTHONW (
    if exist "%SNAPCAST_PYTHONW%" (
        start "" "%SNAPCAST_PYTHONW%" "snapcast_app.py"
        exit /b 0
    )
)
if defined SNAPCAST_PYTHON (
    if exist "%SNAPCAST_PYTHON%" (
        start "" "%SNAPCAST_PYTHON%" "snapcast_app.py"
        exit /b 0
    )
)

REM First-time automatic setup: detect Python 3.10-3.12 (fallback to python)
set "PY_CMD="
py -3.12 --version >nul 2>&1 && set "PY_CMD=py -3.12"
if not defined PY_CMD (py -3.11 --version >nul 2>&1 && set "PY_CMD=py -3.11")
if not defined PY_CMD (py -3.10 --version >nul 2>&1 && set "PY_CMD=py -3.10")
if not defined PY_CMD (python --version >nul 2>&1 && set "PY_CMD=python")

if not defined PY_CMD (
    echo [SnapCast] Python 3.10-3.12 was not found on this PC.
    echo [SnapCast] Please install Python 3.10-3.12 from https://www.python.org/downloads/
    echo [SnapCast] Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

echo [SnapCast] First-time setup: creating virtual environment...
%PY_CMD% -m venv venv
if errorlevel 1 (
    echo [SnapCast] Failed to create virtual environment.
    pause
    exit /b 1
)

echo [SnapCast] Installing dependencies from requirements.txt...
"venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [SnapCast] Failed to install dependencies. Check your internet connection and Python version ^(3.10-3.12^).
    pause
    exit /b 1
)

echo.
echo [SnapCast] Setup complete! Launching SnapCast...
echo [SnapCast] Note: The local speech model ^(~0.5 GB CPU / ~1.5 GB NVIDIA GPU^) will auto-download on your first voice command.
echo [SnapCast] Text commands work immediately.
echo.

if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "snapcast_app.py"
    exit /b 0
)
start "" "venv\Scripts\python.exe" "snapcast_app.py"
exit /b 0
