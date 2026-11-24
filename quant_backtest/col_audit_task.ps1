# weekly source column audit (K178; SYSTEM-safe path via C:\aios junction)
# audit exit 1 = broken-source suspects -> alert_fail_wrap.py feishu alert.
# all-ASCII per system-task-deploy command-line rule.
[Console]::OutputEncoding = [Text.Encoding]::UTF8   # PS5.1 redirect keeps UTF-8 readable
$log = 'C:\Temp\col_audit_task.log'
$sched = 'C:\Temp\col_audit_sched.log'
# 2026-11-24 DSH-Lead：原写法 `& py ... *> $log` 之后 $LASTEXITCODE 为空，
# 下一行 `if ($null -eq $rc) { $rc = 1 }` 就把每一次都判成 1 ——
# 实证：手动跑 source_col_audit.py 真实 rc=0、输出「=== 结论：全绿（FAIL 0）===」，
# 而 col_audit_sched.log 连续 8 天（11-17..11-24）全是 exit=1，且 col_audit_task.log 是 0 字节。
# 改 Start-Process -Wait -PassThru：$proc.ExitCode 恒为 int，不需任何兜底。
# stdout/stderr 分两个文件落（*-重定向无法拆流），跑完把 err 追加进 log 保持"一个日志"的用法。
$errTmp = 'C:\Temp\col_audit_task.err.log'
$proc = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
    -ArgumentList @('-X','utf8','C:\aios\quant_backtest\source_col_audit.py',
                    '--json','C:\aios\quant_backtest\reports\col_audit.json') `
    -NoNewWindow -Wait -PassThru `
    -RedirectStandardOutput $log -RedirectStandardError $errTmp
$rc = $proc.ExitCode
if ((Test-Path -LiteralPath $errTmp) -and (Get-Item -LiteralPath $errTmp).Length -gt 0) {
    Add-Content -LiteralPath $log -Value (Get-Content -LiteralPath $errTmp -Encoding UTF8) -Encoding utf8
}
# K180: regenerate summary html (regardless of audit rc - FAIL needs it too)
& 'C:\Program Files\Python311\python.exe' -X utf8 `
    'C:\aios\quant_backtest\gen_col_audit_summary.py' 1>$null 2>$null
('exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $sched -Append -Encoding utf8
if ($rc -ne 0) {
    & 'C:\Program Files\Python311\python.exe' -X utf8 `
        'C:\aios\news_collector\alert_fail_wrap.py' source_col_audit $rc $log `
        1>$null 2>$null
}
exit $rc
