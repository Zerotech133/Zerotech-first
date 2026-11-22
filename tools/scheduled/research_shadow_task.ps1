# research_shadow_task.ps1 - research shadow ledgers refresh, daily 20:00
# 2026-11-16 scheduling fix: env_shadow.jsonl / chanlun_regime.json were
# manual-only artifacts and went stale (11-08 / 11-06). Both scripts rebuild
# their full product each run (idempotent). 20:00 = after TdxSync batches
# (17:35-18:05) and manifest heal. ASCII-only per house rule of
# start_tdx_tail_sync.ps1 (PS5.1 reads BOM-less UTF-8 as GBK; a multi-byte
# tail can swallow the newline and merge the next code line - hit live on
# first replay 2026-11-16, chanlun_regime step was silently skipped).
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Continue'

$py = 'C:\Program Files\Python311\python.exe'
if (-not $PSScriptRoot) { throw 'need -File execution; $PSScriptRoot is empty' }
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$log  = 'C:\Temp\research_shadow_task.log'

function Write-TaskLog([string]$m) {
    ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $m) |
        Out-File $log -Append -Encoding utf8 -Width 4096
}

Write-TaskLog 'start research_shadow_task'
$failed = 0

# step 1: env_shadow (gate shadow ledger)
$s1 = Join-Path $root 'tools\research\env_shadow.py'
if (Test-Path $s1) {
    $o1 = (& $py -X utf8 $s1 --json 2>&1 | Out-String -Width 4096)
    $r1 = $LASTEXITCODE
    $o1 -split "`r?`n" | Where-Object { $_.Trim() -ne '' } |
        Select-Object -Last 8 | ForEach-Object { Write-TaskLog ('  env_shadow| ' + $_) }
    Write-TaskLog ('  env_shadow rc=' + $r1)
    if ($r1 -ne 0) { $failed = 1 }
} else {
    Write-TaskLog ('ABORT: missing ' + $s1); $failed = 1
}

# step 2: chanlun_regime (market regime; default asof=auto -> latest index shard date)
$s2 = Join-Path $root 'tools\research\chanlun_regime.py'
if (Test-Path $s2) {
    $o2 = (& $py -X utf8 $s2 2>&1 | Out-String -Width 4096)
    $r2 = $LASTEXITCODE
    $o2 -split "`r?`n" | Where-Object { $_.Trim() -ne '' } |
        Select-Object -Last 8 | ForEach-Object { Write-TaskLog ('  chanlun_regime| ' + $_) }
    Write-TaskLog ('  chanlun_regime rc=' + $r2)
    if ($r2 -ne 0) { $failed = 1 }
} else {
    Write-TaskLog ('ABORT: missing ' + $s2); $failed = 1
}

Write-TaskLog ('exit=' + $failed)
exit $failed
