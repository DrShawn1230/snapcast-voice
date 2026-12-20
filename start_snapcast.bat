@echo off
cd /d "%~dp0"
if exist "local.env.bat" call "local.env.bat"
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "snapcast_app.py"
    exit /b 0
)
if exist "venv\Scripts\python.exe" (
    start "" "venv\Scripts\python.exe" "snapcast_app.py"
    exit /b 0
)
if defined SNAPCAST_PYTHONW (
    start "" "%SNAPCAST_PYTHONW%" "snapcast_app.py"
    exit /b 0
)
if defined SNAPCAST_PYTHON (
    start "" "%SNAPCAST_PYTHON%" "snapcast_app.py"
    exit /b 0
)
where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "snapcast_app.py"
    exit /b 0
)
where python >nul 2>&1
if %errorlevel%==0 (
    start "" python "snapcast_app.py"
    exit /b 0
)
echo [SnapCast] Python not found. Create a venv or set SNAPCAST_PYTHON.
pause
