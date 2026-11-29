#!/usr/bin/env bash
# Tehran Trading Bot - database backup script (Linux/macOS)
# Creates a consistent online backup of the SQLite database and keeps the
# newest N files (see KEEP). For PostgreSQL deployments use pg_dump instead.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KEEP="${KEEP:-14}"

if [[ -n "${DATABASE_URL:-}" && "${DATABASE_URL}" == postgres* ]]; then
  echo "[backup] DATABASE_URL detected - delegating to pg_dump"
  STAMP="$(date +%Y%m%d_%H%M%S)"
  OUT="${BACKUP_DIR:-$PROJECT_DIR/backups}/trading_bot_${STAMP}.sql"
  mkdir -p "$(dirname "$OUT")"
  pg_dump "$DATABASE_URL" > "$OUT"
  echo "[backup] written: $OUT"
else
  cd "$PROJECT_DIR"
  OUT="${BACKUP_DIR:-backups}/trading_bot_$(date +%Y%m%d_%H%M%S).db"
  python - "$OUT" <<'PY'
import sys
sys.path.insert(0, ".")
from config.settings import Settings
from app.database.db import Database

settings = Settings.from_env()
db = Database(settings.db_path, url=settings.database_url or None)
path = db.backup_to(sys.argv[1])
print(f"[backup] written: {path}")
db.close()
PY
fi

# retention: keep newest KEEP backups
ls -1t "${BACKUP_DIR:-$PROJECT_DIR/backups}"/trading_bot_* 2>/dev/null \
  | tail -n +"$((KEEP + 1))" | while read -r old; do
    rm -f -- "$old" && echo "[backup] pruned old backup: $old"
  done
echo "[backup] done"
