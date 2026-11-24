# fut daily quant task (K162-E F4): fut_scan (F1+F2 snapshot) + fut_backtest (F3 matrix)
# K182-D refresh-chain expansion: + fut_walkforward (F3 robustness) + cn_fut_backtest (F3b CN matrix)
# cn_fut_backtest runs on Python311 (tushare lives there, NOT in the uv tool env)
# ASCII only - SYSTEM-safe path via C:\aios junction (same as start_portal_api.ps1)
$log = 'C:\Temp\fut_daily_task.log'
$py = "$env:APPDATA\uv\tools\tradingview-mcp-server\Scripts\python.exe"
try {
    # K-mig (10-16): cn_fut needs TUSHARE_TOKEN for bare ts.pro_api();
    # XT_DATA_KEY doubles as the tushare pro token (see index_daily.py _token P0-4)
    $envFile = 'C:\aios\quant_backtest\.env.local'
    if (Test-Path $envFile) {
        Get-Content $envFile -Encoding UTF8 | ForEach-Object {
            if ($_ -match '^XT_DATA_KEY=') { $env:TUSHARE_TOKEN = ($_ -split '=', 2)[1].Trim() }
        }
    }
    ('starting ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if (-not (Test-Path $py)) {
        ('ERR uv tool python missing: ' + $py) | Out-File $log -Append -Encoding utf8
        exit 1
    }
    # 2026-11-24 DSH-Lead：四处 `& py ... 1> out 2> err` 之后 $LASTEXITCODE 全为空，
    # 而 L31 的 `if ($rc1 -ne 0 -or ...)` 对空值恒真 -> 每天都 exit 1（假红）。
    # 实证：futquant_notify_task.log 里 `starting` 与 `exit=` 同一秒，4 个 python 全被
    # 重定向害死（与 DbDumpDaily 完全同型）。改 Start-Process -Wait -PassThru 逐个取 ExitCode。
    function Invoke-PyStep([string]$exe, [string]$script, [string]$outLog, [string]$errLog) {
        $p = Start-Process -FilePath $exe -ArgumentList @('-X','utf8',$script) `
            -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog
        return $p.ExitCode
    }
    $rc1 = Invoke-PyStep $py 'C:\aios\tools\fut_scan.py' 'C:\Temp\fut_scan_out.log' 'C:\Temp\fut_scan_err.log'
    $rc2 = Invoke-PyStep $py 'C:\aios\tools\fut_backtest.py' 'C:\Temp\fut_backtest_out.log' 'C:\Temp\fut_backtest_err.log'
    $rc3 = Invoke-PyStep $py 'C:\aios\tools\fut_walkforward.py' 'C:\Temp\fut_walkforward_out.log' 'C:\Temp\fut_walkforward_err.log'
    $rc4 = Invoke-PyStep 'C:\Program Files\Python311\python.exe' 'C:\aios\tools\cn_fut_backtest.py' 'C:\Temp\cn_fut_out.log' 'C:\Temp\cn_fut_err.log'
    ('fut_scan exit=' + $rc1 + ' fut_backtest exit=' + $rc2 + ' fut_walkforward exit=' + $rc3 + ' cn_fut exit=' + $rc4 + ' ' + (Get-Date -Format s)) |
        Out-File $log -Append -Encoding utf8
    if ($rc1 -ne 0 -or $rc2 -ne 0 -or $rc3 -ne 0 -or $rc4 -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py fut_daily ($rc1 * 1000 + $rc2 * 100 + $rc3 * 10 + $rc4) C:\Temp\fut_backtest_err.log 1>$null 2>$null
        exit 1
    }
    exit 0
} catch {
    ('ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    exit 1
}
