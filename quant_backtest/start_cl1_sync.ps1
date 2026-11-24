# K211 CL-1 daily graph sync: chanlun_pool + seats + volume -> Neo4j
# Slot: daily 18:10 (after KG-TdxSync 17:40, before next-morning 08:05 resonance report)
# Idempotent full sync (kg_build_cl1.py upsert). ASCII only - junction path.
# Dual-file redirect (K213): python output separate from status log.
$log = 'C:\Temp\kg_cl1_sync.log'
$out = 'C:\Temp\kg_cl1_out.log'
$err = 'C:\Temp\kg_cl1_err.log'
try {
    ('starting ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
# 2026-11-24 green-audit: rc via Start-Process -Wait -PassThru
    $proc = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' -ArgumentList @('-X','utf8','C:\aios\quant_backtest\kg_build_cl1.py') -NoNewWindow -Wait -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $rc = $proc.ExitCode
    ('exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py cl1_sync $rc $err 1>$null 2>$null
    }
    exit $rc
} catch {
    ('ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py cl1_sync 999 $err 1>$null 2>$null
    exit 1
}
