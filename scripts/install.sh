#!/usr/bin/env bash
# ============================================================
# Tehran Trading Bot - Linux installer
# ============================================================
set -e
cd "$(dirname "$0")/.."

echo "============================================"
echo " Tehran Trading Bot - Installation"
echo "============================================"

if ! command -v python3 &>/dev/null; then
    echo "[ERROR] python3 not found. Install Python 3.12+ first."
    exit 1
fi

if [ ! -d .venv ]; then
    echo "[1/3] Creating virtual environment..."
    python3 -m venv .venv
else
    echo "[1/3] Virtual environment already exists."
fi

echo "[2/3] Installing dependencies..."
source .venv/bin/activate
pip install --upgrade pip -q
pip install -r requirements.txt -q

echo "[3/3] Preparing environment files..."
[ -f .env ] || cp .env.example .env
mkdir -p data logs backups

echo ""
echo "Running automated test suite......"
python -m pytest tests/ -q || true

echo ""
echo "Installation complete. Start with: scripts/run.sh"
