# KgLeidenSummary launcher: Leiden Top-community LLM summaries (ASCII only, junction path)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$log = 'C:\Temp\kg_leiden_summary_task.log'
try {
# 2026-11-24 green-audit: rc via Start-Process -Wait -PassThru
    $proc = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' -ArgumentList @('-X','utf8','C:\aios\zerobound-kg\kg_leiden_summary.py') -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'C:\Temp\kg_leiden_summary_out.log' -RedirectStandardError 'C:\Temp\kg_leiden_summary_err.log'
    $rc = $proc.ExitCode
    ('kg_leiden_summary exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py kg_leiden_summary $rc C:\Temp\kg_leiden_summary_err.log 1>$null 2>$null
    }
    exit $rc
} catch {
    ('kg_leiden_summary ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py kg_leiden_summary 9 $log 1>$null 2>$null
    exit 1
}
