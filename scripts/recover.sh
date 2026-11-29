#!/usr/bin/env bash
# Tehran Trading Bot - recovery script (Linux/macOS)
# Restores a database backup. Use with care: the running bot must be stopped.
#   ./scripts/recover.sh backups/trading_bot_20261126_090000.db
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP="${1:-}"

if [[ -z "$BACKUP" ]]; then
  echo "usage: $0 <backup file (path inside backups/ or absolute)>"
  echo "available backups:"
  ls -1t "$PROJECT_DIR/backups" 2>/dev/null || true
  exit 1
fi

# resolve relative backup paths against backups/
if [[ ! -f "$BACKUP" && -f "$PROJECT_DIR/backups/$BACKUP" ]]; then
  BACKUP="$PROJECT_DIR/backups/$BACKUP"
fi
if [[ ! -f "$BACKUP" ]]; then
  echo "[recovery] backup not found: $BACKUP"
  exit 1
fi

if [[ "$BACKUP" == *.sql ]]; then
  if [[ -z "${DATABASE_URL:-}" || "${DATABASE_URL}" != postgres* ]]; then
    echo "[recovery] a .sql restore needs DATABASE_URL pointing at PostgreSQL"
    exit 1
  fi
  psql "$DATABASE_URL" < "$BACKUP"
else
  cd "$PROJECT_DIR"
  python - "$BACKUP" <<'PY'
import shutil
import sys
from pathlib import Path

sys.path.insert(0, ".")
from config.settings import Settings

settings = Settings.from_env()
target = Path(settings.db_path)
source = Path(sys.argv[1])

if target.exists():
    keep = target.with_suffix(".db.pre-recovery")
    shutil.copy2(target, keep)
    print(f"[recovery] previous database saved as {keep.name}")

shutil.copy2(source, target)
# remove stale WAL/SHM files so SQLite rebuilds them from the restored file
for suffix in ("-wal", "-shm"):
    p = target.parent / (target.name + suffix)
    if p.exists():
        p.unlink()
print(f"[recovery] restored {source.name} -> {target}")
print("[recovery] start the application to verify, then change the password "
      "if the backup is older than the last password change")
PY
fi
echo "[recovery] done"
