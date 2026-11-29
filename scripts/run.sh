#!/usr/bin/env bash
# ============================================================
# Tehran Trading Bot - Linux launcher
# ============================================================
set -e
cd "$(dirname "$0")/.."
if [ ! -d .venv ]; then
    echo "[ERROR] Virtual environment missing. Run scripts/install.sh first."
    exit 1
fi
source .venv/bin/activate
echo "Starting Tehran Trading Bot..."
echo "Dashboard: http://127.0.0.1:5000"
exec python main.py --init-demo
