# Zhice data chain watchdog (2026-11-18)
# Root cause it guards against:
#   2026-11-18 15:08:44 machine rebooted from Start Menu; Docker Desktop AutoStart
#   was False, so the engine never came up -> PG 5446 down -> 8105 API and the
#   scheduler both died. 43 minutes of total data-chain outage with zero alerting.
#
# Dependency order: Docker/PG (5446) -> API (8105) -> scheduler.
# Never start API/scheduler before PG is reachable; they just die again.
#
# Idempotent. Safe to run every 5 minutes. Writes one line per run.

$ErrorActionPreference = 'SilentlyContinue'
# Boot probe: proves whether the script actually starts under the scheduler context
# (2026-11-18: task reported LastTaskResult=0 but main log got no new line).
try {
    $bootDir = 'C:\Temp\zhice_watchdog'
    New-Item -ItemType Directory -Force -Path $bootDir | Out-Null
    ('boot ' + (Get-Date -Format 'HH:mm:ss') +
     ' pid=' + $PID +
     ' cwd=' + (Get-Location).Path +
     ' ps=' + $PSVersionTable.PSVersion.ToString()) |
        Out-File (Join-Path $bootDir 'boot.log') -Append -Encoding UTF8
} catch { }
$stamp   = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
$logDir  = 'C:\Temp\zhice_watchdog'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log     = Join-Path $logDir ('watchdog-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

function Log([string]$m) {
    Add-Content -Path $log -Value ('[' + $stamp + '] ' + $m) -Encoding UTF8
}

$code    = 'C:\项目\zhice-os-v2-windows-20260920\code'
$python  = Join-Path $code '.venv\Scripts\python.exe'
$docker  = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'

function Test-Port([int]$p) {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect('127.0.0.1', $p, $null, $null)
        $ok  = $iar.AsyncWaitHandle.WaitOne(1500)
        if (-not $ok) { return $false }
        $c.EndConnect($iar)
        return $true
    } catch { return $false } finally { $c.Close() }
}

function Get-Procs([string]$pattern) {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match $pattern }
}

$actions = @()

# ---- 1. Docker / PG ------------------------------------------------------
$pgUp = Test-Port 5446
if (-not $pgUp) {
    $dd = Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue
    if (-not $dd) {
        if (Test-Path $docker) {
            Start-Process -FilePath $docker
            $actions += 'docker:launched'
        } else {
            $actions += 'docker:missing-exe'
        }
    } else {
        $actions += 'docker:running-but-pg-down'
    }
    # Docker needs ~20-60s to bring the engine + containers up
    for ($i = 0; $i -lt 24; $i++) {
        Start-Sleep -Seconds 5
        if (Test-Port 5446) { $pgUp = $true; $actions += ('docker:pg-up-after-' + ((($i+1)*5)) + 's'); break }
    }
    if (-not $pgUp) {
        Log (($actions -join ' | ') + ' | RESULT=pg-still-down')
        exit 1
    }
}

# ---- 2. API 8105 --------------------------------------------------------
$apiUp = Test-Port 8105
if (-not $apiUp) {
    $env:PYTHONPATH = Join-Path $code 'src'
    $out = Join-Path $logDir 'api.out.log'
    $err = Join-Path $logDir 'api.err.log'
    Start-Process -FilePath $python `
        -ArgumentList '-m','uvicorn','zhice_os_v2.api.main:app','--host','127.0.0.1','--port','8105' `
        -WorkingDirectory $code -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 2
        if (Test-Port 8105) { $apiUp = $true; break }
    }
    if ($apiUp) { $actions += 'api:restarted' } else { $actions += 'api:start-failed' }
}

# ---- 3. Scheduler -------------------------------------------------------
$sched = Get-Procs 'zhice_os_v2\.scheduler'
if (-not $sched) {
    $env:PYTHONPATH = Join-Path $code 'src'
    Start-Process -FilePath $python `
        -ArgumentList '-m','zhice_os_v2.scheduler' `
        -WorkingDirectory $code -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'sched.out.log') `
        -RedirectStandardError  (Join-Path $logDir 'sched.err.log')
    Start-Sleep -Seconds 8
    $sched = Get-Procs 'zhice_os_v2\.scheduler'
    if ($sched) { $actions += 'scheduler:restarted' } else { $actions += 'scheduler:start-failed' }
}

# ---- Summary ------------------------------------------------------------
$pgTxt    = if (Test-Port 5446) { 'up' } else { 'DOWN' }
$apiTxt   = if (Test-Port 8105) { 'up' } else { 'DOWN' }
$schedTxt = if ((Get-Procs 'zhice_os_v2\.scheduler')) { 'up' } else { 'DOWN' }
$actTxt   = if ($actions.Count -gt 0) { $actions -join ',' } else { 'none' }

Log ("pg=$pgTxt api=$apiTxt scheduler=$schedTxt actions=$actTxt")

if ($pgTxt -eq 'up' -and $apiTxt -eq 'up' -and $schedTxt -eq 'up') { exit 0 } else { exit 1 }
