# BuildCatalogDaily wrapper  (2026-11-25)
#
# 为什么需要这个任务（闭环断点实证）：
#   补齐任务（TushareTailSync 02:10 / TdxTailSync 04:30 / TdxSync_A~D 17:35~18:05）
#   每天都在跑且 Result=0，但 **build_catalog 没有任何调度** ——
#   全仓计划任务 args 搜 build_catalog 命中 0。
#   于是 catalog.json 停在 2026-11-24 20:49，govern 读的是旧快照：
#     · 表已补到最新，govern 仍报旧日期
#     · ts_ths_member 就是典型：parquet 当天还在写，catalog 停 10-13，被报「42 天断更」
#   本任务把「补齐 → 重建 → 复核」的中间一段接上。
#
# 时刻选择 06:00：
#   TushareTailSync 02:10 起跑（实测约 7s~数分钟）、TdxTailSync 04:30 起跑，
#   留 1.5 小时缓冲；跑完 08:20 的 guba 采集与 08:25 的 govern 复核都基于新快照。
#
# 实测：单次重建 210 秒（261 张表 / 28 万文件扫描），故 ExecutionTimeLimit 设 15 分钟。
#
# 三铁律：stdout/stderr 分文件、状态日志只用 ASCII、rc != 0 交给 alert_fail_wrap。
#
# 退出码：0 = 重建成功；1 = 失败；2 = 脚本自身异常。
param(
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'

$py = 'C:\Program Files\Python311\python.exe'
$workdir = 'C:\项目\老田的AI助手\quant_backtest'
$script = 'C:\项目\老田的AI助手\quant_backtest\build_catalog.py'
$out = 'C:\Temp\build_catalog.out'
$err = 'C:\Temp\build_catalog.err'
$log = 'C:\Temp\build_catalog_status.log'
$alertPy = 'C:\项目\老田的AI助手\news_collector\alert_fail_wrap.py'

if ($DryRun) {
    Write-Output ('DRYRUN py=' + $py + ' script=' + $script)
    exit 0
}

Add-Content -Path $log -Value ('start ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')) -Encoding ascii
try {
    $p = Start-Process -FilePath $py -ArgumentList @('-X','utf8',$script) -WorkingDirectory $workdir `
        -RedirectStandardOutput $out -RedirectStandardError $err `
        -PassThru -Wait -WindowStyle Hidden
    $rc = $p.ExitCode
} catch {
    Add-Content -Path $log -Value ('spawn_error ' + $_.Exception.Message) -Encoding ascii
    exit 2
}

$stamp = ''
$cj = 'C:\项目\老田的AI助手\quant_backtest\data\catalog.json'
if (Test-Path $cj) {
    $stamp = (Get-Item $cj).LastWriteTime.ToString('yyyy-MM-ddTHH:mm:ss')
}
Add-Content -Path $log -Value ('exit=' + $rc + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss') + ' catalog_mtime=' + $stamp) -Encoding ascii


# 2026-11-25: catalog 重建成功后同步 warehouse_registry。
# 不加这段的话 warehouse_registry.catalog_sha256 会立刻落后，
# 导致 portal/tests/test_dw_catalog_alignment.py 在每次重建后必红
# (实测本任务每 2 小时跑一次 -> 一天最多红 12 次)。
# align 失败不影响主 rc: 它是元数据对齐, 不是数据本体。
if ($rc -eq 0) {
    $alignPy = 'C:\项目\老田的AI助手\tools\datawarehouse\registry_align.py'
    $alignOut = 'C:\Temp\registry_align.out'
    $alignErr = 'C:\Temp\registry_align.err'
    try {
        $ap = Start-Process -FilePath $py -ArgumentList @('-X','utf8',$alignPy,'--apply','--json') `
            -WorkingDirectory 'C:\项目\老田的AI助手' `
            -RedirectStandardOutput $alignOut -RedirectStandardError $alignErr `
            -PassThru -Wait -WindowStyle Hidden
        Add-Content -Path $log -Value ('align_rc=' + $ap.ExitCode) -Encoding ascii
    } catch {
        Add-Content -Path $log -Value ('align_spawn_error ' + $_.Exception.Message) -Encoding ascii
    }
}

if ($rc -ne 0 -and (Test-Path $alertPy)) {
    & $py -X utf8 $alertPy build_catalog $rc $log 1>$null 2>$null
}
exit $rc
