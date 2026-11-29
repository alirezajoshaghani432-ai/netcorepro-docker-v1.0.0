@echo off
REM ============================================================
REM Tehran Trading Bot - Windows launcher
REM ============================================================
if not exist .venv (
    echo [ERROR] Virtual environment missing. Run scripts\install.bat first.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
echo Starting Tehran Trading Bot...
echo Dashboard: http://127.0.0.1:5000  (close this window to stop)
python main.py --init-demo
pause
