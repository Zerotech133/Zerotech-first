# 议事队列定时开盘（2026-11-22）
# 用途：计划任务每 30 分钟跑一次，检查有哪些议题到点了 → 打包开盘 → 统计 → 流转。
# 幂等：同一条议题已被 flush 过就跳过（status=flushed）。

$ErrorActionPreference = 'Continue'
$log = 'C:\Temp\council_sched.log'
$py = 'C:\Program Files\Python311\python.exe'
$work = 'C:\aios\portal'

function Write-Log($msg) {
    ('{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg) |
        Out-File -FilePath $log -Append -Encoding utf8
}

Write-Log '=== 议事调度检查 ==='

# 1) 看有没有到点的
$dueOut = & $py -X utf8 "$work\council_queue.py" --due 2>&1 | Out-String
if ($dueOut -match '没有到点的议题') {
    Write-Log 'due: none'
    exit 0
}

Write-Log "due: 有到期议题"
Write-Log ($dueOut -replace "`r`n", ' | ').Substring(0, [Math]::Min(400, $dueOut.Length))

# 2) 逐级别 flush
foreach ($lv in @('P0', 'P1', 'P2', 'P3')) {
    $out = & $py -X utf8 "$work\council_queue.py" --flush --level $lv 2>&1 | Out-String
    if ($out -match '没有可开的议题') { continue }
    Write-Log "[$lv] flushed"
    Write-Log ($out -replace "`r`n", ' | ')
}

Write-Log '=== 完成 ==='
exit 0
