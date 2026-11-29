# Tehran Trading Bot - recovery script (Windows PowerShell)
# Restores a database backup. Stop the running bot first!
#   .\scripts\recover.ps1 backups\trading_bot_20261126_090000.db
param(
    [Parameter(Mandatory = $true)]
    [string]$Backup
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $ProjectDir

if (-not (Test-Path $Backup)) {
    $alt = Join-Path $ProjectDir "backups\$Backup"
    if (Test-Path $alt) { $Backup = $alt }
    else {
        Write-Host "[recovery] backup not found: $Backup"
        Write-Host "available backups:"
        Get-ChildItem backups -ErrorAction SilentlyContinue | Format-Table Name, Length, LastWriteTime
        exit 1
    }
}

python -c "import sys; sys.path.insert(0, '.'); from scripts._recover import recover; recover(r'$Backup')"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[recovery] done"
