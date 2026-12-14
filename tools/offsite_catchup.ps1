#requires -Version 5.1
<#
.SYNOPSIS
    Catch-up pusher for missed offsite backups (idempotent, quiet when link is down).

.DESCRIPTION
    Background (2026-10-30): a daily backup ran fine locally on 2026-10-29 while the
    VPN link was down; the offsite push failed, an alert fired, but nothing retried
    when the link came back. The gap sat until a human pushed it manually.

    What this script does, every run:
      1. Probe aiosbackup@10.205.0.118 with ssh (one retry). If unreachable:
         append a SKIP line to the log and exit 0. No alert storm.
      2. For each of the last -SinceDays days (not including today):
           * if the remote tar-set dir <RemoteRoot>/<yyyy-MM-dd> is missing AND a
             local tar set exists -> run tools/offsite_push_remote.ps1 -Date <day>
           * if the remote vault dir <RemoteRoot>/vault/<yyyy-MM-dd> is missing AND a
             local vault day dir exists -> run tools/offsite_push_vault.ps1 -Date <day>
      2b. For each of the last -SinceDbDays days (not including today): same
          idempotent check for the db band backups\db\<yyyy-MM-dd> ->
          tools/offsite_push_db.ps1 (tiered: Sunday day dirs = weekly anchor,
          i.e. include zhice_os_v2.sql.gz; other days = daily file set).
      3. Re-check remote existence, append a one-line summary, exit:
           0 = nothing missing, or every missing day was pushed and verified
           3 = at least one day still missing after the attempt
           1 = unexpected error (bad paths, push script missing, ...)

    Safety rules (same as the two push scripts it calls):
      * The push scripts are idempotent and verify with SHA256 on both sides; this
        script never deletes anything and never touches remote paths outside the
        dated backup roots.
      * Days whose local copy is absent are skipped (nothing to push from).
      * Pure ASCII (Windows PowerShell 5.1 reads BOM-less UTF-8 .ps1 as CP936).

.PARAMETER SinceDays
    Look-back window in days (default 7, 1..60). Day 0 (today) is excluded because
    the daily backup runs at 03:00; a partial "today" set is never treated as a gap.

.PARAMETER DryRun
    Print the plan and exit; no network writes, no pushes, no receipts.

.PARAMETER ForceProbeFail
    Test switch: behave as if ssh probe failed (used to verify the quiet path).

.PARAMETER MockRemoteMissing
    Test switch: treat these yyyy-MM-dd dates as remote-missing during detection
    (only meaningful with -DryRun; never pushes). Comma-separated.

.PARAMETER LogPath
    Append-only log (default C:\Temp\offsite_catchup.log).

.PARAMETER ProbeRoots
    Test switch: print the resolved roots (toolsDir/repoRoot/workspace/
    BackupRoot/VaultRoot/DbRoot) as one PROBE| line and exit BEFORE any log,
    ssh probe, push or receipt write. Pure read.

.PARAMETER BackoffSeconds
    Sleep between two pushes (default 5) so the link is not saturated.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\offsite_catchup.ps1 -DryRun
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\offsite_catchup.ps1 -SinceDays 3
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\offsite_catchup.ps1 -ForceProbeFail
#>
# ---------------------------------------------------------------------------
# [2026-11-26] 本脚本的 workspace 由 $PSScriptRoot 推导，而 $PSScriptRoot 保留
# **调用时使用的路径**。C:\aios 是 C:\项目\老田的AI助手 的 Junction，因此同一个
# 物理文件用不同路径调用会推导出不同 workspace：
#
#   经 C:\aios\tools\offsite_catchup.ps1                  -> workspace=C:\      -> VaultRoot=C:\_vault        (空，静默跳过)
#   经 C:\项目\老田的AI助手\tools\offsite_catchup.ps1    -> workspace=C:\项目  -> VaultRoot=C:\项目\_vault  (正确)
#
# 计划任务曾用 junction 路径调用，C:\_vault 恰好存在（只有 2026-11-08 一个目录），
# 所以不报错、不报警，每天扫空目录后返回 OK/INCOMPLETE ——
# 导致 2026-11-25、2026-11-26 的备份集从未被推送（2026-11-26 手工补齐）。
#
# [2026-12-14] 已修复：脚本入口先把 $repoRoot 处的 Junction 解析为物理路径再向上
# 推导 workspace，因此经 C:\aios 或物理路径调用都会得到同一个 workspace/VaultRoot；
# 仍支持显式传 -VaultRoot / -BackupRoot 覆盖。不要复制本脚本到别处。
# ---------------------------------------------------------------------------

[CmdletBinding()]
param(
    [ValidateRange(1, 60)][int]$SinceDays = 3,
    [ValidateRange(1, 60)][int]$SinceDbDays = 7,
    [switch]$DryRun,
    [switch]$ForceProbeFail,
    [string]$MockRemoteMissing = '',
    [string]$LogPath = 'C:\Temp\offsite_catchup.log',
    [string]$BackupRoot = '',
    [string]$VaultRoot = '',
    [switch]$ProbeRoots,
    [int]$BackoffSeconds = 5
)

$ErrorActionPreference = 'Continue'

if (-not $PSScriptRoot) { throw 'Cannot resolve $PSScriptRoot. Run this file with -File.' }
$toolsDir   = [string]($PSScriptRoot -replace '^\\\\\?\\', '')
$repoRoot   = Split-Path -Parent $toolsDir
# [2026-12-14] Junction guard: $PSScriptRoot keeps the invocation path, so the
# scheduled-task entry C:\aios\tools\offsite_catchup.ps1 makes $repoRoot the
# C:\aios junction and a second Split-Path would yield workspace=C:\ ->
# VaultRoot=C:\_vault (stale 2026-11-08 only; silent vault gaps). Resolve the
# reparse point to its physical target before walking up, so both entry points
# derive the same workspace (C:\项目) and VaultRoot (C:\项目\_vault). If the
# reparse target is missing, fail loudly instead of scanning a wrong root.
# PS 5.1 Get-Item .Target returns a 1-element String[]; take element 0 and
# strip any \\?\ extended-length prefix so Split-Path/Join-Path keep working.
$repoItem = Get-Item -LiteralPath $repoRoot -Force -ErrorAction Stop
if ($repoItem.LinkType) {
    if (-not $repoItem.Target) { throw ('Cannot resolve repo-root reparse point: {0}' -f $repoRoot) }
    $repoRoot = [string]($repoItem.Target | Select-Object -First 1)
    $repoRoot = $repoRoot -replace '^\\\\\?\\', ''
    if (-not (Test-Path -LiteralPath $repoRoot -PathType Container)) {
        throw ('Repo-root reparse target missing: {0}' -f $repoRoot)
    }
}
$workspace  = Split-Path -Parent $repoRoot
if (-not $BackupRoot) { $BackupRoot = Join-Path $repoRoot 'backups' }
if (-not $VaultRoot) { $VaultRoot = Join-Path $workspace '_vault' }
$PushTar    = Join-Path $toolsDir 'offsite_push_remote.ps1'
$PushVault  = Join-Path $toolsDir 'offsite_push_vault.ps1'
# 2026-12-07: db band coverage (backups\db\<day>, produced by ZhiceDailyBackup 03:30).
# The band had ZERO offsite copies; pusher is offsite_push_db.ps1 (tiered:
# daily files every day, zhice_os_v2.sql.gz only on Sunday anchors).
$PushDb     = Join-Path $toolsDir 'offsite_push_db.ps1'
$DbRoot     = Join-Path $repoRoot 'backups\db'

if ($ProbeRoots) {
    # Test-only read probe: print resolved roots, exit BEFORE any log/ssh/push.
    Write-Host ('PROBE|toolsDir={0}|repoRoot={1}|workspace={2}|BackupRoot={3}|VaultRoot={4}|DbRoot={5}' -f `
        $toolsDir, $repoRoot, $workspace, $BackupRoot, $VaultRoot, $DbRoot)
    exit 0
}

$RemoteHost = 'aiosbackup@10.205.0.118'
$RemoteRoot = '/home/aios-offsite'
$Key        = 'C:\Users\t\.ssh\zeroq_deploy'
$SshOpts    = @('-i', $Key, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15')

function Write-Log {
    param([string]$Message)
    $line = ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    Write-Host $line
    try {
        $logDir = Split-Path -Parent $LogPath
        if ($logDir -and -not (Test-Path -LiteralPath $logDir)) {
            New-Item -ItemType Directory -Force -Path $logDir | Out-Null
        }
        $line | Add-Content -LiteralPath $LogPath -Encoding UTF8
    } catch {
        Write-Host ('[warn] log append failed: {0}' -f $_.Exception.Message)
    }
}

function Invoke-RemoteText {
    param([string]$Command)
    $raw = & ssh @SshOpts $RemoteHost $Command 2>&1
    return @{ Code = $LASTEXITCODE; Out = (($raw | Out-String).Trim()) }
}

function Test-RemoteDir {
    param([string]$Path)
    if ($script:MockMissing -contains $Path) { return $false }
    $r = Invoke-RemoteText ("test -d '{0}' && echo PRESENT || echo ABSENT" -f $Path)
    return ($r.Out -match 'PRESENT')
}

function Find-LocalTarSet {
    param([string]$Day)
    if (-not (Test-Path -LiteralPath $BackupRoot)) { return $null }
    $d = Get-ChildItem -LiteralPath $BackupRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like ($Day + '*') } |
        Sort-Object Name -Descending | Select-Object -First 1
    return $d
}

function Find-LocalVaultDay {
    param([string]$Day)
    $p = Join-Path $VaultRoot $Day
    if (Test-Path -LiteralPath $p -PathType Container) { return (Get-Item -LiteralPath $p) }
    return $null
}

function Get-ReceiptState {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $text = (Get-Content -LiteralPath $Path -Raw -ErrorAction SilentlyContinue)
    if ($text -match 'mismatch=0' -and $text -match 'missing=0') { return 'OK' }
    return 'BAD'
}

# ---------------------------------------------------------------- main
Write-Log ('=== offsite catchup start === dryrun={0} since={1}d forceprobe={2} vault={3} backup={4}' -f `
    [bool]$DryRun, $SinceDays, [bool]$ForceProbeFail, $VaultRoot, $BackupRoot)

$script:MockMissing = @()
if ($MockRemoteMissing) {
    foreach ($m in ($MockRemoteMissing -split ',')) {
        $mm = $m.Trim()
        if ($mm -match '^\d{4}-\d{2}-\d{2}$') {
            $script:MockMissing += (($RemoteRoot.TrimEnd('/')) + '/' + $mm)
            $script:MockMissing += (($RemoteRoot.TrimEnd('/')) + '/vault/' + $mm)
        }
    }
}

if ($ForceProbeFail) {
    Write-Log 'probe : FAIL (forced by -ForceProbeFail) -> SKIP quiet, nothing pushed'
    exit 0
}

if (-not $DryRun) {
    $probe = Invoke-RemoteText 'echo OK'
    if ($probe.Code -ne 0 -or $probe.Out -notmatch 'OK') {
        Write-Log ('probe : FAIL (ssh unreachable) -> SKIP quiet; first 160 chars: {0}' -f `
            ($probe.Out -replace "`r?`n", ' ').Substring(0, [Math]::Min(160, ($probe.Out -replace "`r?`n", ' ').Length)))
        exit 0
    }
    Write-Log 'probe : OK (aiosbackup ssh reachable)'
} else {
    Write-Log 'probe : skipped (-DryRun)'
}

$missingDays = @()
$pushed = @()
$skippedLocal = @()

for ($i = 1; $i -le $SinceDays; $i++) {
    $day = (Get-Date).AddDays(-1 * $i).ToString('yyyy-MM-dd')
    $tarRemote = ($RemoteRoot.TrimEnd('/')) + '/' + $day
    $vaultRemote = ($RemoteRoot.TrimEnd('/')) + '/vault/' + $day
    $tarLocal = Find-LocalTarSet -Day $day
    $vaultLocal = Find-LocalVaultDay -Day $day

    if (-not $tarLocal -and -not $vaultLocal) {
        $skippedLocal += $day
        continue
    }

    $tarPresent = $true
    $vaultPresent = $true
    if ($tarLocal) { $tarPresent = Test-RemoteDir -Path $tarRemote }
    if ($vaultLocal) { $vaultPresent = Test-RemoteDir -Path $vaultRemote }

    # 2026-11-28 (t_aabb4611): 回执与推送解耦 —— 远程目录已存在（稳态）时旧逻辑直接
    # continue，offsite_push_remote.ps1 永不被调用，本地备份代永远缺
    # offsite_remote_receipt.txt → DW-Daily backup section 连日报 rc=1。
    # 现在「远程缺失 **或** 本地回执非 OK」都触发 push（push 脚本幂等：
    # 远程已在时走 verify 分支并补写回执，不重推数据）。
    $tarReceiptOk = $true
    $vaultReceiptOk = $true
    if ($tarLocal)   { $tarReceiptOk   = (Get-ReceiptState -Path (Join-Path $tarLocal.FullName 'offsite_remote_receipt.txt')) -eq 'OK' }
    if ($vaultLocal) { $vaultReceiptOk = (Get-ReceiptState -Path (Join-Path (Join-Path $VaultRoot $day) 'offsite_vault_receipt.txt')) -eq 'OK' }

    if (($tarPresent -and $tarReceiptOk) -and ($vaultPresent -and $vaultReceiptOk)) { continue }

    $dayMissing = @()
    if (-not $tarPresent) { $dayMissing += 'tar' }
    if (-not $vaultPresent) { $dayMissing += 'vault' }
    $missingDays += ('{0}({1})' -f $day, ($dayMissing -join '+'))

    if ($DryRun) {
        if (-not $tarPresent -or -not $tarReceiptOk)   { Write-Log ('[PLAN] push tar   {0}' -f $day) }
        if (-not $vaultPresent -or -not $vaultReceiptOk) { Write-Log ('[PLAN] push vault {0}' -f $day) }
        continue
    }

    if (-not $tarPresent -or -not $tarReceiptOk) {
        Write-Log ('push : tar {0} ...' -f $day)
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $PushTar -Date $day 2>&1
        $rc = $LASTEXITCODE
        $outTail = (($out | Out-String).Trim())
        if ($outTail.Length -gt 400) { $outTail = $outTail.Substring($outTail.Length - 400) }
        Write-Log ('push : tar {0} rc={1} tail={2}' -f $day, $rc, ($outTail -replace "`r?`n", ' | '))
        $receipt = $null
        if ($tarLocal) { $receipt = Get-ReceiptState -Path (Join-Path $tarLocal.FullName 'offsite_remote_receipt.txt') }
        if ($rc -eq 0 -or $receipt -eq 'OK') { $pushed += ('{0}:tar' -f $day) }
        if ($BackoffSeconds -gt 0) { Start-Sleep -Seconds $BackoffSeconds }
    }
    if (-not $vaultPresent -or -not $vaultReceiptOk) {
        Write-Log ('push : vault {0} ...' -f $day)
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $PushVault -Date $day 2>&1
        $rc = $LASTEXITCODE
        $outTail = (($out | Out-String).Trim())
        if ($outTail.Length -gt 400) { $outTail = $outTail.Substring($outTail.Length - 400) }
        Write-Log ('push : vault {0} rc={1} tail={2}' -f $day, $rc, ($outTail -replace "`r?`n", ' | '))
        $vreceipt = Get-ReceiptState -Path (Join-Path (Join-Path $VaultRoot $day) 'offsite_vault_receipt.txt')
        if ($rc -eq 0 -or $vreceipt -eq 'OK') { $pushed += ('{0}:vault' -f $day) }
        if ($BackoffSeconds -gt 0) { Start-Sleep -Seconds $BackoffSeconds }
    }
}

# ---------------------------------------------------------------- db band loop (2026-12-07)
# Same idempotent pattern as tar/vault: remote dir present AND local receipt OK
# -> steady state, skip. Otherwise invoke offsite_push_db.ps1 (it verifies and
# rewrites the receipt without re-copying when the remote day already exists).
$dbPushed = @()
for ($i = 1; $i -le $SinceDbDays; $i++) {
    $day = (Get-Date).AddDays(-1 * $i).ToString('yyyy-MM-dd')
    $dbLocal = Join-Path $DbRoot $day
    if (-not (Test-Path -LiteralPath $dbLocal -PathType Container)) { continue }
    $dbRemote = ($RemoteRoot.TrimEnd('/')) + '/db/' + $day
    $dbPresent = Test-RemoteDir -Path $dbRemote
    $dbReceiptOk = (Get-ReceiptState -Path (Join-Path $dbLocal 'offsite_db_receipt.txt')) -eq 'OK'
    if ($dbPresent -and $dbReceiptOk) { continue }

    if ($DryRun) {
        Write-Log ('[PLAN] push db {0}' -f $day)
        continue
    }

    $dow = [datetime]::ParseExact($day, 'yyyy-MM-dd', $null).DayOfWeek
    $tier = $(if ($dow -eq [System.DayOfWeek]::Sunday) { 'weekly' } else { 'daily' })
    Write-Log ('push : db {0} tier={1} ...' -f $day, $tier)
    $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $PushDb -Date $day -Tier $tier 2>&1
    $rc = $LASTEXITCODE
    $outTail = (($out | Out-String).Trim())
    if ($outTail.Length -gt 400) { $outTail = $outTail.Substring($outTail.Length - 400) }
    Write-Log ('push : db {0} rc={1} tail={2}' -f $day, $rc, ($outTail -replace "`r?`n", ' | '))
    if ($rc -eq 0 -or (Get-ReceiptState -Path (Join-Path $dbLocal 'offsite_db_receipt.txt')) -eq 'OK') { $dbPushed += $day }
    if ($BackoffSeconds -gt 0) { Start-Sleep -Seconds $BackoffSeconds }
}

# ---------------------------------------------------------------- final state
$stillMissing = @()
if (-not $DryRun -and $missingDays.Count -gt 0) {
    for ($i = 1; $i -le $SinceDays; $i++) {
        $day = (Get-Date).AddDays(-1 * $i).ToString('yyyy-MM-dd')
        $tarLocal = Find-LocalTarSet -Day $day
        $vaultLocal = Find-LocalVaultDay -Day $day
        if (-not $tarLocal -and -not $vaultLocal) { continue }
        $tarRemote = ($RemoteRoot.TrimEnd('/')) + '/' + $day
        $vaultRemote = ($RemoteRoot.TrimEnd('/')) + '/vault/' + $day
        # 2026-11-29 (AI1): 目录存在不等于完整，receipt 也要 OK
        if ($tarLocal) {
            $tarDirOk = Test-RemoteDir -Path $tarRemote
            $tarRcOk = ((Get-ReceiptState -Path (Join-Path $tarLocal.FullName 'offsite_remote_receipt.txt')) -eq 'OK')
            if (-not $tarDirOk -or -not $tarRcOk) { $stillMissing += ('{0}:tar' -f $day) }
        }
        if ($vaultLocal) {
            $vaultDirOk = Test-RemoteDir -Path $vaultRemote
            $vaultRcOk = ((Get-ReceiptState -Path (Join-Path (Join-Path $VaultRoot $day) 'offsite_vault_receipt.txt')) -eq 'OK')
            if (-not $vaultDirOk -or -not $vaultRcOk) { $stillMissing += ('{0}:vault' -f $day) }
        }
    }
    # db band final re-check (same contract: remote dir present AND receipt OK)
    for ($i = 1; $i -le $SinceDbDays; $i++) {
        $day = (Get-Date).AddDays(-1 * $i).ToString('yyyy-MM-dd')
        $dbLocal = Join-Path $DbRoot $day
        if (-not (Test-Path -LiteralPath $dbLocal -PathType Container)) { continue }
        $dbRemote = ($RemoteRoot.TrimEnd('/')) + '/db/' + $day
        $dbDirOk = Test-RemoteDir -Path $dbRemote
        $dbRcOk = ((Get-ReceiptState -Path (Join-Path $dbLocal 'offsite_db_receipt.txt')) -eq 'OK')
        if (-not $dbDirOk -or -not $dbRcOk) { $stillMissing += ('{0}:db' -f $day) }
    }
}

Write-Log ('summary : scanned={0}d dbScanned={1}d missing={2} pushed={3} dbPushed={4} stillMissing={5} localOnly={6}' -f `
    $SinceDays, $SinceDbDays, ($missingDays -join ', '), ($pushed -join ', '), ($dbPushed -join ', '), ($stillMissing -join ', '), ($skippedLocal -join ','))

if ($DryRun) {
    Write-Log 'result : DRY-RUN OK (plan only)'
    exit 0
}
if ($stillMissing.Count -gt 0) {
    Write-Log 'result : INCOMPLETE - some days still missing; alerts/next run will retry'
    exit 3
}
Write-Log 'result : OK'
exit 0
