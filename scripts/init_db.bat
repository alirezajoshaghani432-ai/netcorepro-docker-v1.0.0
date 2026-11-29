@echo off
REM Tehran Trading Bot - database initialization (Windows)
setlocal
cd /d "%~dp0.."
if exist .venv\Scripts\python.exe (
    .venv\Scripts\python.exe scripts\init_db.py --init-demo %*
) else (
    python scripts\init_db.py --init-demo %*
)
endlocal
