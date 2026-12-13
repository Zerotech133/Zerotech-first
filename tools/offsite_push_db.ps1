#requires -Version 5.1
<#
.SYNOPSIS
    Offsite pusher for the daily DB backup band (backups\db\<yyyy-MM-dd>).

.DESCRIPTION
    Companion to tools/offsite_push_vault.ps1 (vault band) and
    tools/offsite_push_remote.ps1 (0745 tar-set band). The DB band
    (produced by ZhiceDailyBackup at 03:30) had ZERO offsite coverage
    until 2026-12-07 (see workspace report: db band = 51.5GB / 31 day
    dirs, single-disk-failure = permanent loss).

    Tier policy (2026-12-07, approved as "A-prime"):
      daily  : quant_pg_alldb.sql.gz + cainiao_mysql_alldb.sql.gz + manifest.json
               (~300MB/day) - pushed every day.
      weekly : zhice_os_v2.sql.gz (~3GB/day and growing 5.7x/month) - pushed
               only for Sunday day-dirs. Rationale: the 0745 chain already
               uploads a zhice FULL encrypted dump daily (zhice_db.sql.gz.enc,
               table-level); the alldb dump here is the fallback dialect, a
               weekly anchor is sufficient and keeps the VPN link sane.
               -Tier daily/weekly overrides the auto rule.

    Safety rules (same contract as the sibling push scripts):
      * Idempotent: remote day dir already present -> verify-only branch,
        receipt gets rewritten, no re-copy (use -Force to recopy).
      * SHA256 verified on both sides; receipt written ONLY into the local
        day dir: offsite_db_receipt.txt (tokens mismatch=/missing= are
        consumed by offsite_catchup.ps1 Get-ReceiptState).
      * Connection-level failures retried with backoff; nothing is ever
        deleted - remote retention is a separate decision, NOT handled here.
      * Pure ASCII source (Windows PowerShell 5.1 reads BOM-less UTF-8 as CP936).

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\offsite_push_db.ps1 -DryRun
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\offsite_push_db.ps1 -Date 2026-12-05
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\offsite_push_db.ps1 -Date 2026-12-06 -Tier weekly
#>
[CmdletBinding()]
param(
    [string]$Date,
    [ValidateSet('auto', 'daily', 'weekly')][string]$Tier = 'auto',
    [switch]$Verify,
    [switch]$Force,
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'

# ---------------------------------------------------------------- retry policy (same as vault push)
$RetryMax      = 3
$RetrySleepSec = @(60, 180)
$ConnErrRe     = 'connect to host|Connection (refused|timed out|closed|reset)|Broken pipe|kex_exchange_identification|Timeout, server|No route to host|Network is unreachable'

if (-not $PSScriptRoot) { throw 'Cannot resolve $PSScriptRoot. Run this file with -File.' }
$repoRoot = Split-Path -Parent $PSScriptRoot
$DbRoot   = Join-Path $repoRoot 'backups\db'
$DbRoot   = [System.IO.Path]::GetFullPath($DbRoot).TrimEnd('\')

$Key        = 'C:\Users\t\.ssh\zeroq_deploy'
$RemoteHost = 'aiosbackup@10.205.0.118'
$RemoteRoot = '/home/aios-offsite'
$RemoteDbRel = 'db'
$SshOpts    = @('-i', $Key, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15')

function Invoke-RemoteOnce {
    param([string]$Command)
    if ($DryRun) { return @{ Code = 0; Out = '(dry-run) ' + $Command } }
    $raw = & ssh @SshOpts $RemoteHost $Command 2>&1
    return @{ Code = $LASTEXITCODE; Out = ($raw | Out-String).Trim() }
}

function Invoke-Remote {
    param([string]$Command, [switch]$NoRetry)
    $attempt = 1
    while ($true) {
        $r = Invoke-RemoteOnce $Command
        if ($r.Code -eq 0) { return $r }
        $isConnErr = ($r.Out -match $ConnErrRe)
        if ($NoRetry -or -not $isConnErr -or $attempt -ge $RetryMax) { return $r }
        $sleep = $RetrySleepSec[[Math]::Min($attempt - 1, $RetrySleepSec.Count - 1)]
        Write-Host ("  [retry] attempt {0}/{1} connection error; sleeping {2}s: {3}" -f $attempt, $RetryMax, $sleep, $r.Out)
        Start-Sleep -Seconds $sleep
        $attempt++
    }
}

# ---------------------------------------------------------------- pick day
if (-not $Date) {
    $latest = Get-ChildItem -LiteralPath $DbRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d{4}-\d{2}-\d{2}$' } |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $latest) { Write-Host 'ERROR: no yyyy-MM-dd day folder under backups\db'; exit 2 }
    $Date = $latest.Name
}
if ($Date -notmatch '^\d{4}-\d{2}-\d{2}$') {
    Write-Host ("ERROR: bad -Date '{0}' (yyyy-MM-dd expected)" -f $Date); exit 2
}
$dayDir = Join-Path $DbRoot $Date
if (-not (Test-Path -LiteralPath $dayDir -PathType Container)) {
    Write-Host ("ERROR: db day folder not found: {0}" -f $dayDir); exit 2
}
$fullDay  = [System.IO.Path]::GetFullPath($dayDir).TrimEnd('\')
$fullRoot = [System.IO.Path]::GetFullPath($DbRoot).TrimEnd('\')
if (-not ($fullDay.StartsWith($fullRoot + '\', [System.StringComparison]::OrdinalIgnoreCase))) {
    Write-Host ("ERROR: day folder escapes the db root: {0}" -f $fullDay); exit 2
}

# ---------------------------------------------------------------- tier -> file set
if ($Tier -eq 'auto') {
    $dow = [datetime]::ParseExact($Date, 'yyyy-MM-dd', $null).DayOfWeek
    $Tier = $(if ($dow -eq [System.DayOfWeek]::Sunday) { 'weekly' } else { 'daily' })
}
# manifest.json always travels with the set; large zhice dump only on weekly anchor.
$nameSet = @('manifest.json', 'quant_pg_alldb.sql.gz', 'cainiao_mysql_alldb.sql.gz')
if ($Tier -eq 'weekly') { $nameSet += 'zhice_os_v2.sql.gz' }

$files = @($nameSet | ForEach-Object {
    $p = Join-Path $dayDir $_
    if (Test-Path -LiteralPath $p -PathType Leaf) { Get-Item -LiteralPath $p }
})
$files = @($files | Where-Object { $_.Name -notmatch '^offsite_db_receipt' })
if (-not $files.Count) {
    Write-Host ("ERROR: no eligible files in db day folder: {0}" -f $dayDir); exit 2
}
$bytes = ($files | Measure-Object -Property Length -Sum).Sum
$remoteTarget = ('{0}/{1}/{2}' -f $RemoteRoot, $RemoteDbRel, $Date)

Write-Host '=== db band offsite push (remote) ==='
Write-Host ("mode   : {0}" -f $(if ($DryRun) { 'DRY-RUN (no network, no writes)' } else { 'REAL RUN' }))
Write-Host ("tier   : {0} (date dow rule: Sunday = weekly anchor)" -f $Tier)
Write-Host ("source : {0}" -f $dayDir)
Write-Host ("target : {0}:{1}/" -f $RemoteHost, $remoteTarget)
Write-Host ("files  : {0}, {1:N0} bytes ({2:N2} MB)" -f $files.Count, $bytes, ($bytes / 1MB))
Write-Host ''

if ($DryRun) {
    Write-Host 'plan (nothing below is executed):'
    Write-Host ("  1) ssh {0} 'mkdir -p {1}'" -f $RemoteHost, $remoteTarget)
    Write-Host ("  2) scp {0} file(s) -> {1}:{2}/" -f $files.Count, $RemoteHost, $remoteTarget)
    Write-Host ("  3) ssh {0} 'cd {1} && sha256sum *' then compare all {2} local hashes" -f $RemoteHost, $remoteTarget, $files.Count)
    Write-Host ("  4) receipt -> {0}" -f (Join-Path $dayDir 'offsite_db_receipt.txt'))
    foreach ($f in $files) {
        Write-Host ("  [plan] {0,-34} {1,14:N0} bytes" -f $f.Name, $f.Length)
    }
    Write-Host ''
    Write-Host 'result : OK (plan only)'
    exit 0
}

# ---------------------------------------------------------------- connectivity
$probe = Invoke-Remote 'echo OK'
if ($probe.Code -ne 0 -or $probe.Out -notmatch 'OK') {
    Write-Host ("ERROR: ssh unreachable after {0} attempt(s): {1}" -f $RetryMax, $probe.Out)
    exit 2
}

# ---------------------------------------------------------------- copy
if (-not $Verify) {
    $exists = Invoke-Remote ("test -d {0} && echo YES || echo NO" -f $remoteTarget)
    if ($exists.Out -match 'YES' -and -not $Force) {
        Write-Host 'remote db day already exists; verifying instead of copying (-Force to recopy)'
    } else {
        $mk = Invoke-Remote ("mkdir -p {0}" -f $remoteTarget)
        if ($mk.Code -ne 0) { Write-Host ("ERROR: mkdir failed: {0}" -f $mk.Out); exit 2 }
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $scpAttempt = 1
        $scpCode = 1
        while ($true) {
            $scpOut = & scp -i $Key -o BatchMode=yes -o ConnectTimeout=15 `
                ($files | ForEach-Object { $_.FullName }) `
                ("{0}:{1}/" -f $RemoteHost, $remoteTarget) 2>&1
            $scpCode = $LASTEXITCODE
            if ($scpCode -eq 0) { break }
            $scpTxt = (($scpOut | Out-String).Trim())
            if ($scpTxt -notmatch $ConnErrRe -or $scpAttempt -ge $RetryMax) { break }
            $sleep = $RetrySleepSec[[Math]::Min($scpAttempt - 1, $RetrySleepSec.Count - 1)]
            Write-Host ("  [retry] scp attempt {0}/{1} failed; sleeping {2}s ({3})" -f $scpAttempt, $RetryMax, $sleep, $scpTxt)
            Start-Sleep -Seconds $sleep
            $scpAttempt++
        }
        $sw.Stop()
        if ($scpCode -ne 0) {
            Write-Host ("ERROR: scp failed rc={0} after {1} attempt(s): {2}" -f $scpCode, $scpAttempt, (($scpOut | Out-String).Trim()))
            exit 1
        }
        $mbps = if ($sw.Elapsed.TotalSeconds -gt 0) { [math]::Round(($bytes / 1MB) / $sw.Elapsed.TotalSeconds, 2) } else { 0 }
        Write-Host ("copy   : done in {0:N0}s ({1} MB/s)" -f $sw.Elapsed.TotalSeconds, $mbps)
    }
} else {
    Write-Host 'copy   : skipped (-Verify)'
}
Write-Host ''

# ---------------------------------------------------------------- verify (sha256 both sides)
$remote = Invoke-Remote ("cd {0} && sha256sum * 2>/dev/null" -f $remoteTarget)
if ($remote.Code -ne 0) {
    Write-Host ("ERROR: remote sha256sum failed: {0}" -f $remote.Out); exit 2
}
$rmap = @{}
foreach ($line in ($remote.Out -split "`n")) {
    $m = [regex]::Match($line, '^([0-9a-f]{64})\s+(.+)$')
    if ($m.Success) { $rmap[$m.Groups[2].Value.Trim()] = $m.Groups[1].Value }
}

$ok = 0; $bad = 0; $miss = 0
foreach ($f in $files) {
    $lh = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLower()
    if (-not $rmap.ContainsKey($f.Name)) {
        Write-Host ("  [MISSING] {0}" -f $f.Name); $miss++; continue
    }
    if ($rmap[$f.Name] -eq $lh) { $ok++ }
    else {
        Write-Host ("  [MISMATCH] {0} local={1} remote={2}" -f $f.Name, $lh.Substring(0, 12), $rmap[$f.Name].Substring(0, 12))
        $bad++
    }
}
Write-Host ("verify : {0} ok, {1} mismatch, {2} missing (of {3})" -f $ok, $bad, $miss, $files.Count)

# ---------------------------------------------------------------- repair
# 2026-12-14 (t_044cc682): same trap as the tar push - an existing-but-incomplete remote
# db day was verify-only forever. Re-copy ONLY missing/mismatched files, re-verify once.
if (-not $Verify -and ($bad -gt 0 -or $miss -gt 0)) {
    Write-Host ("repair : {0} missing / {1} mismatch; re-copying only those files ..." -f $miss, $bad)
    foreach ($f in $files) {
        $fHash = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLower()
        if (-not $rmap.ContainsKey($f.Name) -or $rmap[$f.Name] -ne $fHash) {
            $scpOne = & scp -i $Key -o BatchMode=yes -o ConnectTimeout=15 `
                $f.FullName `
                ('{0}:{1}/' -f $RemoteHost, $remoteTarget) 2>&1
            if ($LASTEXITCODE -ne 0) {
                Write-Host ("  [repair FAIL] {0}: {1}" -f $f.Name, (($scpOne | Out-String).Trim()))
            } else {
                Write-Host ("  [repair OK]   {0}" -f $f.Name)
            }
        }
    }
    $remote2 = Invoke-Remote ('cd {0} && sha256sum * 2>/dev/null' -f $remoteTarget)
    if ($remote2.Code -ne 0) {
        Write-Host ("ERROR: remote sha256sum failed after repair: {0}" -f $remote2.Out)
        exit 2
    }
    $rmap = @{}
    foreach ($line in ($remote2.Out -split "`n")) {
        $m = [regex]::Match($line, '^([0-9a-f]{64})\s+(.+)$')
        if ($m.Success) { $rmap[$m.Groups[2].Value.Trim()] = $m.Groups[1].Value }
    }
    $ok = 0; $bad = 0; $miss = 0
    foreach ($f in $files) {
        $lh = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLower()
        if (-not $rmap.ContainsKey($f.Name)) { Write-Host ('  [MISSING] {0}' -f $f.Name); $miss++; continue }
        if ($rmap[$f.Name] -eq $lh) { $ok++ } else { Write-Host ('  [MISMATCH] {0}' -f $f.Name); $bad++ }
    }
    Write-Host ("verify : after repair: {0} ok, {1} mismatch, {2} missing (of {3})" -f $ok, $bad, $miss, $files.Count)
}

# ---------------------------------------------------------------- receipt (same contract as vault push)
if (-not $Verify) {
    $stampNow = Get-Date -Format 'yyyy-MM-ddTHH:mm:ss'
    $rc = ("offsite db band: {0} -> {1}:{2} | tier={3} files={4} ok={5} mismatch={6} missing={7} at={8}" -f `
        $dayDir, $RemoteHost, $remoteTarget, $Tier, $files.Count, $ok, $bad, $miss, $stampNow)
    $rc | Set-Content -LiteralPath (Join-Path $dayDir 'offsite_db_receipt.txt') -Encoding UTF8
    Write-Host ("receipt: {0}" -f (Join-Path $dayDir 'offsite_db_receipt.txt'))
}

Write-Host ''
if ($bad -gt 0 -or $miss -gt 0) {
    Write-Host 'RESULT: FAIL - remote copy differs from source; DO NOT treat as a backup.'
    exit 1
}
Write-Host 'RESULT: OK - remote db band copy is byte-identical to the source.'
exit 0
