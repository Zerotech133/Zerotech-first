# research_premarket_task.ps1 - AI premarket brief, daily 08:15
# 2026-11-16 scheduling fix: premarket_latest.json had NO scheduled owner
# (the old premarket analysis task no longer exists). ASCII-only per house rule of
# start_tdx_tail_sync.ps1: PS5.1 reads BOM-less UTF-8 as ANSI/GBK and a
# multi-byte tail can swallow the newline and merge the next code line.
# The script has its own double trading-day gate (today + next open);
# on holidays it skips cleanly with rc=0. No --push: produce only.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Continue'

$py = 'C:\Program Files\Python311\python.exe'
# Derive paths from this script's own location (same rule as houfeng_daily_task.ps1).
if (-not $PSScriptRoot) { throw 'need -File execution; $PSScriptRoot is empty' }
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$log  = 'C:\Temp\research_premarket_task.log'

function Write-TaskLog([string]$m) {
    ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $m) |
        Out-File $log -Append -Encoding utf8 -Width 4096
}

Write-TaskLog 'start research_premarket_task'
$script = Join-Path $root 'quant_backtest\premarket.py'
if (-not (Test-Path $script)) { Write-TaskLog ('ABORT: missing ' + $script); exit 1 }

$out = (& $py -X utf8 $script 2>&1 | Out-String -Width 4096)
$rc  = $LASTEXITCODE
$out -split "`r?`n" | Where-Object { $_.Trim() -ne '' } |
    Select-Object -Last 12 | ForEach-Object { Write-TaskLog ('  ' + $_) }
Write-TaskLog ('exit=' + $rc)
exit $rc
