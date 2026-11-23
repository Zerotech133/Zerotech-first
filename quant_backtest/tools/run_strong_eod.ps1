# StrongEod launcher (2026-11-23)
# 为什么要中间这层：pythonw.exe 无控制台，strong_scan.py 的 print 全部丢失，
# 2026-11-23 15:45 那次跑 11 分钟被终止，事后无任何日志可查。
# 这里用 python.exe + 重定向，保证每轮都有 out/err 落盘。
$ErrorActionPreference = 'Continue'
$py   = 'C:\Program Files\Python311\python.exe'
$root = 'C:\aios\quant_backtest'
$logd = 'C:\Temp\strong_eod'
if (-not (Test-Path $logd)) { New-Item -ItemType Directory -Path $logd -Force | Out-Null }
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$out = Join-Path $logd "strong_eod_$stamp.out"
$err = Join-Path $logd "strong_eod_$stamp.err"
$t0 = Get-Date
("[{0}] START scan" -f $t0.ToString('HH:mm:ss')) | Tee-Object -FilePath $out

$p = Start-Process -FilePath $py -ArgumentList @('-X','utf8','strong_scan.py') -WorkingDirectory $root -RedirectStandardOutput $out -RedirectStandardError $err -PassThru -WindowStyle Hidden -Wait
$rc = $p.ExitCode
$sec = [int]((Get-Date) - $t0).TotalSeconds
("[{0}] scan exit={1} elapsed={2}s" -f (Get-Date).ToString('HH:mm:ss'), $rc, $sec) | Tee-Object -FilePath $out -Append

if ($rc -eq 0) {
    ("[{0}] START card --send" -f (Get-Date).ToString('HH:mm:ss')) | Tee-Object -FilePath $out -Append
    $p2 = Start-Process -FilePath $py -ArgumentList @('-X','utf8','strong_card.py','--send') -WorkingDirectory $root -RedirectStandardOutput ($out + '.card') -RedirectStandardError ($err + '.card') -PassThru -WindowStyle Hidden -Wait
    ("[{0}] card exit={1}" -f (Get-Date).ToString('HH:mm:ss'), $p2.ExitCode) | Tee-Object -FilePath $out -Append
}
# 只保留最近 10 份
Get-ChildItem $logd -File | Sort-Object LastWriteTime -Descending | Select-Object -Skip 20 | Remove-Item -Force -ErrorAction SilentlyContinue
exit $rc