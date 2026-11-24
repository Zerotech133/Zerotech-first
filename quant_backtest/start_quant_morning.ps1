# quant morning battle-plan launcher (ASCII only, junction path)
# K98: Start-Process -PassThru ExitCode is always EMPTY in Task Scheduler here
# (6 log lines "morning exit= " prove it; null-guard cannot catch empty string;
# exit '' = 0 -> fake green, alert_fail never fires). Use & + $LASTEXITCODE.
$log = 'C:\Temp\quant_morning_task.log'
try {
    # 2026-11-24 DSH-Lead：上面 K98 的注释结论已过时，实测推翻了它。
    # 实测 A：& py ... 1> out 2> err -> out/err 均 0 字节、python 秒退（等于没跑），
    #         $LASTEXITCODE 为空 -> 走兜底变 1 -> 日志连续 8 天 morning exit=1（假红，
    #         而且真实业务一次都没执行，alert 说的是假事）。
    # 实测 B：Start-Process -Wait -PassThru 的 $proc.ExitCode 在本机恒为 Int32
    #         （sys.exit(7) -> 7）。K98 当时判"总是空"应是测量方式问题。
    # 故改用 Start-Process —— 与今日已修的 7 处同形态。
    $proc = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
        -ArgumentList @('C:\aios\quant_backtest\runner.py','--morning') `
        -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput 'C:\Temp\quant_morning_out.log' `
        -RedirectStandardError 'C:\Temp\quant_morning_err.log'
    $rc = $proc.ExitCode
    ('morning exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py quant_morning $rc C:\Temp\quant_morning_err.log 1>$null 2>$null
    }
    exit $rc
} catch {
    ('morning ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    exit 1
}
