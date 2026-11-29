# Tehran Trading Bot - database backup script (Windows PowerShell)
# Creates a consistent online backup of the SQLite database.
param(
    [string]$BackupDir = ""
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $ProjectDir

if (-not $BackupDir) { $BackupDir = Join-Path $ProjectDir "backups" }
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$Out = Join-Path $BackupDir "trading_bot_$Stamp.db"

python -c "import sys; sys.path.insert(0, '.'); from config.settings import Settings; from app.database.db import Database; s = Settings.from_env(); db = Database(s.db_path, url=s.database_url or None); print('[backup] written:', db.backup_to(r'$Out')); db.close()"

# retention: keep newest 14 backups
Get-ChildItem -Path $BackupDir -Filter "trading_bot_*.db" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip 14 |
    ForEach-Object { Remove-Item $_.FullName -Force; Write-Host "[backup] pruned: $($_.Name)" }

Write-Host "[backup] done"
