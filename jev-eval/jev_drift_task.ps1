# VERSION: jev_drift_task v1 (2026-10-17, K-ORG-160 daily drift monitor wrapper)
$ErrorActionPreference = 'Stop'
# log under project review_data (S4U task verified writable, same as jev_backfill)
$log = Join-Path $PSScriptRoot 'review_data\jev_drift_task.log'
if (-not (Test-Path -LiteralPath (Split-Path $log))) {
    New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
}
function W([string]$m) {
    ("[{0}] {1}" -f (Get-Date -Format 'MM-dd HH:mm:ss'), $m) |
        Out-File -LiteralPath $log -Append -Encoding utf8
}
try {
    try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
    W 'P0 start'
    # python resolution (house rule, same as jev_backfill_task.ps1)
    $py = 'C:\Program Files\Python311\python.exe'
    if (-not (Test-Path -LiteralPath $py)) {
        $py = (Get-Command python.exe -ErrorAction Stop).Source
    }
    # single pass drift check (default args); stdout captured for exit code passthrough
    $ErrorActionPreference = 'Continue'
# 2026-11-24 green-audit: pipe capture forces PS5.1 to wait; keeps $out line-array and log text
    $out = @(& $py -X utf8 (Join-Path $PSScriptRoot 'jev_drift.py') 2>&1 | ForEach-Object { "$_" })
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    W ('P1 exit=' + $code + ' out=' + ($out -join ' | '))

    # 2026-10-26 K-ORG-20261026-JEVROLE: 夜间独占收工后，顺带生成 JEV 三席日报。
    # 刻意不阻塞、不改本任务退出码：日报生成失败只留痕（P3 行），不污染漂移监控结果。
    $rolesPy = Join-Path (Split-Path $PSScriptRoot -Parent) 'tools\jev_roles_daily.py'
    if (Test-Path -LiteralPath $rolesPy) {
# 2026-11-24 green-audit: pipe capture forces PS5.1 to wait; keeps $out line-array and log text
        $rolesOut = @(& $py -X utf8 $rolesPy 2>&1 | ForEach-Object { "$_" })
        W ('P3 jev_roles exit=' + $LASTEXITCODE + ' out=' + ($rolesOut -join ' | '))
    } else {
        W ('P3 jev_roles SKIP: not found ' + $rolesPy)
    }
    # log cap ~400KB: keep tail
    if ((Get-Item -LiteralPath $log).Length -gt 400KB) {
        $tail = Get-Content -LiteralPath $log -Tail 200 -Encoding UTF8
        Set-Content -LiteralPath $log -Value $tail -Encoding UTF8
        W 'P2 log rotated'
    }
    # P4 (2026-10-26 K-DATA-20261026-JEVAUDIT): JEV audit ledger + T+1 posterior + calibration
    # (read-only news.db; writes only agent_platform/data/jev_audit)
    $auditPy = Join-Path (Split-Path $PSScriptRoot -Parent) 'tools\jev_audit.py'
    if (Test-Path -LiteralPath $auditPy) {
# 2026-11-24 green-audit: pipe capture forces PS5.1 to wait; keeps $out line-array and log text
        $auditOut = @(& $py -X utf8 -B $auditPy --days 45 2>&1 | ForEach-Object { "$_" })
        W ('P4 jev_audit exit=' + $LASTEXITCODE + ' out=' + (($auditOut | Select-Object -Last 3) -join ' | '))
    } else {
        W ('P4 jev_audit SKIP: not found ' + $auditPy)
    }
    # P5 (2026-10-30 JEVROTATE): jev-eval/logs 轮转（gate/card/review/qdbridge）。
    # jev_common 每条日志独立 open/append/close -> 外部重命名安全；保留 14 天，gzip 回收。
    # 失败不阻塞、不改本任务退出码（只留痕）。
    # 2026-11-05 JEV-LOGROT：常驻服务的 .err/.out 句柄被子进程持有，rename 必然 WinError 32；
    # rotate_logs.py 已改为三级策略（rename / copy_truncate / deferred），占用/延后都给 rc=0，
    # 日志行里的 mode= 即判读依据：mode=rename 快路、mode=copy_truncate 占用降级、mode=deferred 延后。
    $rotPy = Join-Path (Split-Path $PSScriptRoot -Parent) 'tools\rotate_logs.py'
    if (Test-Path -LiteralPath $rotPy) {
        # 2026-10-31 DRIFTPLUS：native 程序的 stderr 在 Stop 偏好下会变成 ErrorRecord 直接 throw，
        # 导致轮转（即使成功/部分失败）把整个 drift wrapper 变成 rc=1。此处局部 Continue。
        $ErrorActionPreference = 'Continue'
# 2026-11-24 green-audit: pipe capture forces PS5.1 to wait; keeps $out line-array and log text
        $rotOut = @(& $py -X utf8 -B $rotPy --execute --gzip --active-guard-min 1 --keep-days 14 2>&1 | ForEach-Object { "$_" })
        $rotRc = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        # 尾两行（模式汇总 + 退码行）都带 mode=；失败时补齐 mode= 摘要，保证判读不丢
        $rotModeHit = @($rotOut | Where-Object { "$_" -match 'mode=' } | Select-Object -Last 1)
        $rotModeText = if ($rotModeHit.Count -gt 0) { ([string]$rotModeHit[-1]).Trim() } else { 'mode=unknown' }
        W ('P5 rotate_logs exit=' + $rotRc + ' ' + $rotModeText + ' out=' + (($rotOut | Select-Object -Last 2) -join ' | '))
    } else {
        W ('P5 rotate_logs SKIP: not found ' + $rotPy)
    }

    exit $code
} catch {
    try { W ('ERR ' + $_.Exception.Message) } catch {}
    exit 1
}
