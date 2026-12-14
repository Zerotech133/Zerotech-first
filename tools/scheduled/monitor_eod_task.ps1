# monitor_eod_task.ps1 - 盘后批量监控 + 飞书告警 每日入口（交易日 15:50，15:40 批后）
#
# 时点：交易日 15:50。为什么是 15:50（不是 15:40 同刻）：
#   · 15:40 close_review_daily（收盘复盘）实测 98–112 秒（launch beacon dur_sec 口径），
#     15:42 前后结束——监控必须在「15:40 批」之后跑，错峰 10 分钟保证批已收口、
#     也不与 15:30-15:45 的 SubPushEod/StrongEod 链路抢卡抢线程；
#   · 引擎只读 curated 行情（daily.parquet 当日收盘数据由 CuratedDailyRefresh 20:40 补），
#     15:50 评估的 PIT 基准 = 最近已落库交易日，PIT 语义与引擎 as_of 口径自洽。
#
# 做什么：python -m analysis.post_monitor ——
#   1) 跑 MON 引擎（analysis.monitor.run_monitor，池 watchlist，告警去重落 monitor.db）；
#   2) 有新告警或运行失败 → 飞书推送（8097 中台 /api/send，kind=monitor:eod，
#      接收人=个人（老田）open_id，critical=含 high 或运行失败）；干净日不打扰；
#   3) 回执落 C:\项目\analysis_work\monitor\eod\<date>.json + eod_history.jsonl。
#
# 退出码（给 Task Scheduler 看，与 close_review 同语义）：
#   0 = 监控成功（无论是否推送）
#   2 = 监控成功但飞书推送失败（fail-visible：告警在、送达没保证 = 故障）
#   3 = 监控运行本身失败
# 2/3 都挂 alert_fail.py 飞书告警（与 close_review 同链路）；推送失败本身
# 已有 post_monitor 的 fail-visible 语义，alert_fail 是第二声哨，不重复轰炸
# （alert_fail 有自己的去重口径）。
#
# 计划任务：\MonitorEod（周计划 MON-FRI 15:50；隐藏窗口 wscript 包装；
# 电池/唤醒策略循 IntradayWatch 加固判例：DisallowStartIfOnBatteries=false、
# StartWhenAvailable=true——见 install 记录与回执）。
param(
    [switch]$WhatIf,
    [string]$Date = '',
    [string]$Log = 'C:\Temp\monitor_eod\monitor_eod_task.log'
)

# ── 启动落痕（P0 同款，2026-11-12 判例）─────────────────────────────────
# 「没启动」与「启动了但秒退」必须可区分：本脚本第一段可执行代码就是落痕。
$LAUNCH = 'C:\Temp\monitor_eod_launch.jsonl'
$T0 = Get-Date

function Write-Launch([string]$kind, [hashtable]$extra) {
    try {
        $o = [ordered]@{
            schema = 'launch/v1'
            kind   = $kind
            task   = 'monitor_eod'
            ts     = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
            day    = (Get-Date).ToString('yyyyMMdd')
            pid    = $PID
            host   = $env:COMPUTERNAME
            user   = $env:USERNAME
            psver  = $PSVersionTable.PSVersion.ToString()
            whatif = [bool]$WhatIf
            date   = $Date
            log    = $Log
        }
        if ($extra) { foreach ($k in $extra.Keys) { $o[$k] = $extra[$k] } }
        $enc = [System.Text.UTF8Encoding]::new($false)
        [System.IO.File]::AppendAllText($LAUNCH, (($o | ConvertTo-Json -Compress) + "`n"), $enc)
    } catch {
        try { ((Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + ' WARN launch beacon failed: ' + $_.Exception.Message) | Out-File $Log -Append -Encoding utf8 } catch { }
    }
}

if ($WhatIf) { Write-Launch 'preview' } else { Write-Launch 'start' }

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Continue'

# 日志目录先行（close_review 无此层——它的 log 是单文件；本任务保留历史）
$logdir = Split-Path $Log -Parent
if (-not (Test-Path $logdir)) { New-Item -ItemType Directory -Path $logdir -Force | Out-Null }
$stamp = (Get-Date).ToString('yyyyMMdd_HHmmss')
$runlog = Join-Path $logdir ("monitor_eod_" + $stamp + ".log")

$py = 'C:\Program Files\Python311\python.exe'
# 与 close_review 同式推导仓库根（物理路径 C:\项目\老田的AI助手）
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$alert = Join-Path $root 'quant_backtest\alert_fail.py'

function Write-Log([string]$msg) {
    ((Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + ' ' + $msg) | Out-File $runlog -Append -Encoding utf8
}

if ($WhatIf) {
    Write-Output "py    = $py"
    Write-Output "root  = $root"
    Write-Output "entry = analysis.post_monitor"
    Write-Output "exists= $(Test-Path (Join-Path $root 'analysis\post_monitor.py'))"
    Write-Output "log   = $runlog"
    exit 0
}

Write-Log "=== monitor_eod start (Date=$Date) ==="

if (-not (Test-Path (Join-Path $root 'analysis\post_monitor.py'))) {
    Write-Log "FATAL analysis/post_monitor.py not found under $root"
    if (Test-Path $alert) { & $py -X utf8 $alert 'MonitorEod' 3 $runlog | Out-Null }
    Write-Launch 'end' @{ rc = 3; ts_rc = 3; stage = 'entry_check'
                          dur_sec = [int](((Get-Date) - $T0).TotalSeconds) }
    exit 3
}

$argv = @('-X', 'utf8', '-m', 'analysis.post_monitor')
if ($Date) { $argv += @('--as-of', $Date) }

# 2026-11-24 green-audit 同款（close_review L99）：pipe capture 强制 PS5.1 等待子进程
$out = @(& $py @argv 2>&1 | ForEach-Object { "$_" })
$rc = $global:LASTEXITCODE

$out | Out-File $runlog -Append -Encoding utf8
Write-Log "=== monitor_eod end rc=$rc ==="

if ($rc -ne 0) {
    if (Test-Path $alert) {
        & $py -X utf8 $alert 'MonitorEod' $rc $runlog | Out-Null
        Write-Log "alert_fail 已挂（rc=$rc）"
    } else {
        Write-Log "alert_fail.py missing, skip notify"
    }
}

Write-Launch 'end' @{ rc = $rc; ts_rc = $rc; stage = if ($rc -eq 0) { 'done' } else { 'fail' }
                    dur_sec = [int](((Get-Date) - $T0).TotalSeconds) }
# 只保留最近 20 份运行日志（strong_eod 同款保留策略）
try {
    Get-ChildItem $logdir -File -Filter 'monitor_eod_*.log' |
        Sort-Object LastWriteTime -Descending | Select-Object -Skip 20 |
        Remove-Item -Force -ErrorAction SilentlyContinue
} catch { }
exit $rc
