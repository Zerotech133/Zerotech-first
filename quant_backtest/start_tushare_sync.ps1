# tushare daily incremental sync launcher (ASCII only, enumerate Chinese path)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$log = 'C:\Temp\tushare_sync_task.log'
try {
    # 20261016换机：优先 C:\aios junction（ASCII 路径直用），保留旧机 E:\ 扫描兜底
    $root = $null
    if (Test-Path 'C:\aios\quant_backtest\tushare_sync.py') {
        $root = 'C:\aios'
    } else {
        $root = (Get-ChildItem E:\ -Directory -ErrorAction SilentlyContinue |
            Where-Object { Test-Path (Join-Path $_.FullName 'quant_backtest\tushare_sync.py') } |
            Select-Object -First 1).FullName
    }
    if (-not $root) { throw 'workspace root not found' }
    $wd = Join-Path $root 'quant_backtest'
    $p = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
        -ArgumentList '-X','utf8','tushare_sync.py','--incremental','--market','all' `
        -WorkingDirectory $wd `
        -RedirectStandardOutput 'C:\Temp\tushare_sync_out.log' `
        -RedirectStandardError 'C:\Temp\tushare_sync_err.log' `
        -PassThru -WindowStyle Hidden
    $null = $p.Handle  # OPS-1004: 句柄缓存，防非交互环境 ExitCode=null（假绿家族）
    $p.WaitForExit()
    $rc = $p.ExitCode
    if ($null -eq $rc) { $rc = 1 }  # null 兜底：宁可误告警不可假绿
    ('tushare_sync exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\quant_backtest\alert_fail.py tushare_sync $rc C:\Temp\tushare_sync_err.log 1>$null 2>$null
    }

      # 2026-11-20 T86: 空壳片当天清理（容错，失败不影响同步结果与退出码）
      try {
          & 'C:\项目\py312\python.exe' -X utf8 'C:\项目\zerobound-kg\factor_proto\tools\quarantine_empty_parquet.py' --apply --move-ratio 0 2>&1 |
              Out-File 'C:\Temp\quarantine_daily.log' -Append -Encoding utf8
      } catch {
          ('[quarantine] ' + $_.Exception.Message) | Out-File 'C:\Temp\quarantine_daily.log' -Append -Encoding utf8
      }
    exit $rc
} catch {
    ('tushare_sync ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    exit 1
}
