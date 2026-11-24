# chanlun US scan launcher (ASCII only, junction path)
# chain: export_us_hk.py --market US (incremental) -> chanlun_scan.py --scan --market US
# data: zhice-db(PG v2_bar_daily) -> data/us/*.parquet -> pool data/chanlun_pool_us.jsonl
$env:PYTHONUTF8 = '1'
$log = 'C:\Temp\chanlun_scan_us_task.log'
try {
    Push-Location 'C:\aios\quant_backtest'
# 2026-11-24 green-audit: rc via Start-Process -Wait -PassThru
    $proc = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' -ArgumentList @('-X','utf8','C:\aios\quant_backtest\export_us_hk.py','--market','US','--batch','200') -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'C:\Temp\chanlun_export_us_out.log' -RedirectStandardError 'C:\Temp\chanlun_export_us_err.log'
    $erc = $proc.ExitCode
    ('export_us exit=' + $erc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    # export fail does not block: scan has its own fresh gate (local vs db)
# 2026-11-24 green-audit: rc via Start-Process -Wait -PassThru
    $proc2 = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' -ArgumentList @('-X','utf8','C:\aios\quant_backtest\chanlun_scan.py','--scan','--market','US') -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'C:\Temp\chanlun_scan_us_out.log' -RedirectStandardError 'C:\Temp\chanlun_scan_us_err.log'
    $rc = $proc2.ExitCode
    Pop-Location
    ('chanlun_scan_us exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py chanlun_scan_us $rc C:\Temp\chanlun_scan_us_err.log 1>$null 2>$null
    }
    exit $rc
} catch {
    Pop-Location -ErrorAction SilentlyContinue
    ('chanlun_scan_us ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py chanlun_scan_us 9 $log 1>$null 2>$null
    exit 1
}
