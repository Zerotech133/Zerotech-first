# Offsite-Oppo-Sync wrapper (CMP-44 #2, 2026-11-28, Seat: TianFeng)
# Opportunistic offsite backup sync: probe first, push only when reachable.
#   zeroq side : tools\offsite_push_vault.ps1 -Date <newest vault day>
#   m5 side    : ops\sync_backup_to_m5.py (LAN-only gate built in)
# Never touches backup_daily.ps1 / daily_bundle.ps1 / patrol scripts.
# Receipt: ops\patrol_receipts\offsite_sync.jsonl (append-only).
# Failure: writes jev-eval\alerts\OPPSYNC_FAILED_<stamp>.flag only; no alert, no rc contagion.
# Encoding: UTF-8 BOM (PS 5.1), non-ASCII comments allowed.

param(
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'
$Repo      = 'C:\aios'
$Receipt   = Join-Path $Repo 'ops\patrol_receipts\offsite_sync.jsonl'
$AlertDir  = Join-Path $Repo 'jev-eval\alerts'
$PushVault = 'C:\项目\老田的AI助手\tools\offsite_push_vault.ps1'
$VaultRoot = 'C:\项目\_vault'
$M5Sync    = Join-Path $Repo 'ops\sync_backup_to_m5.py'
$Py311     = 'C:\Program Files\Python311\python.exe'
$SshKey    = 'C:\Users\t\.ssh\zeroq_deploy'
$ZeroqSsh  = 'aiosbackup@10.205.0.118'
$Stamp     = Get-Date -Format 'yyyy-MM-dd_HHmmss'

function Write-Receipt([hashtable]$obj) {
    $obj.ts = (Get-Date -Format 'yyyy-MM-ddTHH:mm:ss')
    $obj.run = $Stamp
    $line = ($obj | ConvertTo-Json -Compress -Depth 4)
    try {
        $dir = Split-Path $Receipt -Parent
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        Add-Content -Path $Receipt -Value $line -Encoding UTF8
    } catch { Write-Host ("receipt write failed: " + $_.Exception.Message) }
    Write-Host $line
}

# ---- 1) zeroq probe ----
$zeroqOk = $false
$zeroqNote = ''
$probe = & ssh -i $SshKey -o BatchMode=yes -o ConnectTimeout=15 $ZeroqSsh 'echo OK' 2>&1
if ($LASTEXITCODE -eq 0 -and ("$probe") -match 'OK') {
    $zeroqOk = $true
    $zeroqNote = 'probe ok'
} else {
    $zeroqNote = ('probe fail rc={0}: {1}' -f $LASTEXITCODE, (("$probe") -replace '\s+', ' ').Substring(0, [Math]::Min(120, ("$probe").Length)))
}

# ---- 2) newest vault day ----
$vaultDate = $null
if ($zeroqOk) {
    $day = Get-ChildItem -LiteralPath $VaultRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d{4}-\d{2}-\d{2}$' } |
        Sort-Object Name -Descending | Select-Object -First 1
    if ($day) { $vaultDate = $day.Name }
}

# ---- 3) zeroq push (idempotent) ----
$zeroqRc = $null
$outLog = Join-Path $env:TEMP ("oppsync_push_" + $Stamp + ".log")
if ($zeroqOk -and $vaultDate) {
    if ($DryRun) {
        Write-Host ("[dry-run] would run: offsite_push_vault.ps1 -Date " + $vaultDate)
        $zeroqRc = 0
    } else {
        # Start-Process + file redirect: PS 5.1 native-stderr-in-pipeline can
        # wedge `& powershell | Out-Null` for minutes on ssh/scp chatter.
        $p = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',$PushVault,'-Date',$vaultDate) -RedirectStandardOutput $outLog -RedirectStandardError ($outLog + '.err') -PassThru -WindowStyle Hidden
        if (-not $p.WaitForExit(2400000)) {          # 40 min hard cap for ~1GB over ssh
            try { $p.Kill() } catch {}
            $zeroqRc = 124
            $zeroqNote = 'push timeout 2400s'
        } else {
            $zeroqRc = 0
            if ($null -ne $p.ExitCode) { $zeroqRc = $p.ExitCode }
        }
    }
} elseif ($zeroqOk -and -not $vaultDate) {
    $zeroqRc = 0
    $zeroqNote = 'no vault day dir; skip push'
}

# ---- 4) m5 opportunistic sync (script self-gates on LAN latency) ----
$m5Rc = $null
$m5Note = ''
if (Test-Path -LiteralPath $Py311) {
    if ($DryRun) {
        Write-Host '[dry-run] would run: sync_backup_to_m5.py (LAN gate inside)'
        $m5Rc = 0
    } else {
        # same wedge-avoidance as zeroq push: file redirect, no pipeline
        $m5Out = Join-Path $env:TEMP ("oppsync_m5_" + $Stamp + ".log")
        $p5 = Start-Process -FilePath $Py311 -ArgumentList @($M5Sync) -RedirectStandardOutput $m5Out -RedirectStandardError ($m5Out + '.err') -PassThru -WindowStyle Hidden
        if (-not $p5.WaitForExit(3600000)) {          # 60 min cap; real LAN transfer of one ~26GB dir takes ~16-19 min
            try { $p5.Kill() } catch {}
            $m5Rc = 124
            $m5Note = 'm5 sync timeout 600s (large-set transfer may still be running detached)'
        } else {
            $m5Rc = 0
            if ($null -ne $p5.ExitCode) { $m5Rc = $p5.ExitCode }
        }
    }
    # rc: 0=synced/noneed 1=LAN down(normal skip) 2=conf/conn 3=partial files
    if ($m5Rc -eq 1) { $m5Note = 'lan-down skip (normal opportunistic)' }
    elseif ($m5Rc -eq 2) { $m5Note = 'conf/conn fail' }
    elseif ($m5Rc -eq 3) { $m5Note = 'partial file failures' }
    else { $m5Note = 'ok' }
} else {
    $m5Note = 'python311 missing'
}

# ---- 5) overall + flag ----
$overall = 'ok'
if ($zeroqRc -ne 0 -or $m5Rc -ge 2) { $overall = 'failed' }
elseif ($m5Rc -eq 1 -or $zeroqOk -eq $false) { if ($overall -eq 'ok') { $overall = 'partial' } }

Write-Receipt @{
    zeroq = @{ probed = $zeroqOk; rc = $zeroqRc; note = $zeroqNote }
    m5    = @{ rc = $m5Rc; note = $m5Note }
    overall = $overall
}

if ($overall -eq 'failed') {
    try {
        if (-not (Test-Path -LiteralPath $AlertDir)) { New-Item -ItemType Directory -Path $AlertDir -Force | Out-Null }
        $flag = Join-Path $AlertDir ("OPPSYNC_FAILED_" + $Stamp + ".flag")
        @(
            ("type=ai_workstation_offsite_oppsync_failed"),
            ("stamp=" + $Stamp),
            ("zeroq_rc=" + $zeroqRc),
            ("m5_rc=" + $m5Rc)
        ) | Set-Content -LiteralPath $flag -Encoding UTF8
        Write-Host ("flag written: " + $flag)
    } catch { Write-Host ("flag write failed: " + $_.Exception.Message) }
}

# exit 0 always: opportunistic failure must not pollute scheduler health view
exit 0
