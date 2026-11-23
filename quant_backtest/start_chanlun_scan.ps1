# chanlun full-market scan launcher (ASCII only, junction path)
# K72: -ScanArgs passthrough (e.g. '--scan --plot' / '--scan --plot --fill-pool-trend')
param([string]$ScanArgs = '')
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$log = 'C:\Temp\chanlun_scan_task.log'
# OPS-0930b 错峰：SWA 补跑时多任务同秒启动（07:52 竞态实证），
# 随机延迟 3-8 分钟打散；正常触发仅晚几分钟无副作用
Start-Sleep -Seconds (Get-Random -Minimum 180 -Maximum 480)
try {
    Push-Location 'C:\aios\quant_backtest'
    $pyArgs = @('-X', 'utf8', 'C:\aios\quant_backtest\chanlun_scan.py', '--scan')
    $extra = @($ScanArgs -split '\s+' | Where-Object { $_ -and $_ -ne '--scan' })
    $pyArgs += $extra
    & 'C:\Program Files\Python311\python.exe' @pyArgs `
        1> C:\Temp\chanlun_scan_out.log 2> C:\Temp\chanlun_scan_err.log
    # 2026-11-24 DSH-Lead：PS 5.1 在 -File 模式下 `& py ... 1> 2>` 之后 $LASTEXITCODE 为空。
    # 实证：chanlun_scan_task.log 从 2026-11-15T07:24:58 起 exit 后面全是空白（历史 30+ 天）。
    # 空值让 L20 `if ($rc -ne 0)` 恒真 -> 每次都去调 alert_fail_wrap（告警通道被空值噪音污染）。
    # 用 $? 兜底：成功记 0、失败记 1；rc 文本单独保留用于日志。
    $rcOk = $?
    $rc = $LASTEXITCODE
    if ($null -eq $rc -or "$rc".Trim() -eq "") { $rc = if ($rcOk) { 0 } else { 1 } }
    Pop-Location
    ('chanlun_scan exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py chanlun_scan $rc C:\Temp\chanlun_scan_err.log 1>$null 2>$null
    }
    exit $rc
} catch {
    Pop-Location -ErrorAction SilentlyContinue
    ('chanlun_scan ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py chanlun_scan 9 $log 1>$null 2>$null
    exit 1
}
