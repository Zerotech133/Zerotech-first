# QuantMetaSync wrapper -- SQLite->PG quant_meta mirror, every 30 min (P1 dual-run phase 1)
# Three-iron-rule wrapper: python out/err to separate files, ASCII status log, rc!=0 -> alert_fail
$ErrorActionPreference = 'Continue'
$out = 'C:\Temp\meta_sync_out.log'
$err = 'C:\Temp\meta_sync_err.log'
$log = 'C:\Temp\meta_sync_task.log'
try {
    ('starting ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    # 2026-11-23：'& python ... 1> $out 2> $err' 会让 $LASTEXITCODE 为空且重定向失效（实测 out/err 均 0 字节），
    # 后果是任务永远 rc=0（假成功）+ $rc -ne 0 对 $null 为真（假告警）+ 日志路径顶进 code 槽（argv 塌陷）。
    # 改用 Start-Process 取真退出码与真日志；取不到就报 99，绝不当 0。
    $p = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
           -ArgumentList '-X','utf8','C:\aios\db_migration\sync_quant_meta.py' `
           -Wait -PassThru -NoNewWindow `
           -RedirectStandardOutput $out -RedirectStandardError $err
    $rc = $p.ExitCode
    if ($null -eq $rc) { $rc = 99 }
    ('exit=' + $rc + ' ' + (Get-Date -Format s)) | Out-File $log -Append -Encoding utf8
    if ($rc -ne 0) {
        & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py meta_sync $rc $err 1>$null 2>$null
    }
    exit $rc
} catch {
    ('ERR ' + $_.Exception.Message) | Out-File $log -Append -Encoding utf8
    & 'C:\Program Files\Python311\python.exe' -X utf8 C:\aios\news_collector\alert_fail_wrap.py meta_sync 999 $err 1>$null 2>$null
    exit 1
}
