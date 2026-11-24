# DataSourceHealth weekly launcher (ASCII only, junction path)
# Runs tools/datawarehouse/data_source_health.py and records the real exit code.
#
# exit code semantics (from the python script):
#   0 = no change, or only improvements
#   1 = at least one source got WORSE (this is the alert-worthy case)
#   2 = script itself crashed
#
# 2026-11-24 created: the health snapshot used to be a one-off manual run;
# now it runs weekly so the data-source inventory stays current.

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'

$log  = 'C:\Temp\data_source_health_task.log'
$out  = 'C:\Temp\data_source_health_out.log'
$err  = 'C:\Temp\data_source_health_err.log'
# python path: prefer the known-good 3.12 with pyyaml
$py = 'C:\项目\py312\python.exe'
if (-not (Test-Path $py)) { $py = 'C:\Program Files\Python311\python.exe' }

('run entered ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8

try {
    $p = Start-Process -FilePath $py `
        -ArgumentList '-X','utf8','C:\aios\tools\datawarehouse\data_source_health.py' `
        -WorkingDirectory 'C:\aios' `
        -RedirectStandardOutput $out `
        -RedirectStandardError  $err `
        -PassThru -WindowStyle Hidden -Wait
    $code = $p.ExitCode
    ('data_source_health exit=' + $code + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8

    # rc=1 means "some source got worse" -> route through the shared alert wrapper
    if ($code -ge 1) {
        & $py -X utf8 'C:\aios\news_collector\alert_fail_wrap.py' data_source_health $code $log 1>$null
    }
    exit $code
} catch {
    ('data_source_health ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & $py -X utf8 'C:\aios\news_collector\alert_fail_wrap.py' data_source_health 9 $log 1>$null
    exit 1
}
