@echo off
REM ============================================================
REM Tehran Trading Bot - Windows installer
REM Creates a virtual environment and installs dependencies.
REM ============================================================
echo ============================================
echo  Tehran Trading Bot - Installation
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.10+ from https://python.org
    echo         and check "Add Python to PATH" during setup.
    pause
    exit /b 1
)

if not exist .venv (
    echo [1/3] Creating virtual environment...
    python -m venv .venv
) else (
    echo [1/3] Virtual environment already exists.
)

echo [2/3] Installing dependencies...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q

echo [3/3] Preparing environment files...
if not exist .env (
    copy .env.example .env >nul
    echo     .env created from .env.example - edit it before live trading!
)
if not exist data mkdir data
if not exist logs mkdir logs
if not exist backups mkdir backups

echo.
echo Running automated test suite...
python -m pytest tests/ -q

echo.
echo ============================================
echo  Installation complete.
echo  Run scripts\run.bat to start the bot.
echo ============================================
pause
