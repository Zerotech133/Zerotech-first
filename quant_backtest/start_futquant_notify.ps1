# K223 FutQuantNotify wrapper (sentinel, next slot 09:35) - alert coverage
# backfill: the sentinel itself is an alerter, but a dead alerter is a
# blind spot - wrapper makes its failure visible via alert_fail.
# Idempotent: same-day re-run exits 0 via state file (K199).
$log = 'C:\Temp\futquant_notify_task.log'
$out = 'C:\Temp\futquant_notify_out.log'
$err = 'C:\Temp\futquant_notify_err.log'
try {
    ('starting ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    # 2026-11-24 DSH-Lead：`& py ... 1> out 2> err` 之后 $LASTEXITCODE 为空 ->
    # L12 记到 `exit=`（空白），L13 的 `if ($rc -ne 0)` 对空值恒真（每次都调 alert_fail_wrap
    # 发一条假告警），而 L16 `exit $rc`（空参数）= exit 0 => 任务永远显示成功（**假绿**）。
    # 实证：C:\Temp\futquant_notify_task.log 从 11-19 到 11-24 每天 `starting` 与 `exit=` 同一秒。
    # 改 Start-Process -Wait -PassThru：$proc.ExitCode 恒为 int，告警与退出码都恢复真实。
    $proc = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
        -ArgumentList @('-X','utf8','C:\aios\quant_backtest\futquant_notify.py') `
        -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $rc = $proc.ExitCode
    ('exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py futquant_notify $rc $err 1>$null 2>$null
    }
    exit $rc
} catch {
    ('ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py futquant_notify 999 $err 1>$null 2>$null
    exit 1
}
