"""Shared restore logic used by recover.sh and recover.ps1."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def recover(backup_path: str) -> int:
    sys.path.insert(0, str(PROJECT_ROOT))
    from config.settings import Settings

    settings = Settings.from_env()
    target = Path(settings.db_path)
    source = Path(backup_path)

    if not source.exists():
        print(f"[recovery] backup not found: {source}")
        return 1

    if target.exists():
        keep = target.with_suffix(".db.pre-recovery")
        shutil.copy2(target, keep)
        print(f"[recovery] previous database saved as {keep.name}")

    shutil.copy2(source, target)
    for suffix in ("-wal", "-shm"):
        stale = target.parent / (target.name + suffix)
        if stale.exists():
            stale.unlink()
    print(f"[recovery] restored {source.name} -> {target}")
    print("[recovery] start the application to verify, then change the password "
          "if the backup is older than the last password change")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: python scripts/_recover.py <backup file>")
        sys.exit(2)
    sys.exit(recover(sys.argv[1]))
