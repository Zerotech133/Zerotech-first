# DataHubCollect daily wrapper  (2026-11-24)
#
# 背景：data_hub 的 collect 闭环只有 guba 一条在跑；eastmoney / sina 的水位停在
#   2026-11-05（19 天没动）。本脚本把 sina 的收盘快照恢复成每日调度。
#
# eastmoney 为什么不在本任务里：它的两个 API 域在本机被连接重置 ——
#   push2his.eastmoney.com / push2.eastmoney.com 均报「基础连接已经关闭: 连接被意外关闭」，
#   direct 与 env 两种出口策略都试过（见 tools/data_hub/net.py），而
#   quote.eastmoney.com 网页域 200、hq.sinajs.cn 200、api.tushare.pro 200。
#   属出口侧阻断，不是代码问题；代码与调度路径已就绪，出口恢复后加一行即可。
#
# 解释器必须是 Python311：py312 的 site-packages 里有
#   __editable__.zhice_os_v2-0.1.0.pth，把 ...\zhice-os-v2...\code\src 注入 sys.path，
#   于是 `import tools` 命中 zhice 的同名包，
#   `python -m tools.data_hub` 直接 No module named tools.data_hub（实测）。
#
# 三铁律（同 start_guba_crawl.ps1）：python 的 stdout / stderr 分文件、
#   状态日志只用 ASCII 时间戳行、rc != 0 交给统一的 alert_fail_wrap。
#
# 退出码语义：0 = 写入成功或上游无新行（no_new）；1 = 取数/校验失败；2 = 脚本自身异常。
#
param(
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'

$root = 'C:\项目\老田的AI助手'
$py = 'C:\Program Files\Python311\python.exe'
$out = 'C:\Temp\data_hub_sina.out'
$err = 'C:\Temp\data_hub_sina.err'
$log = 'C:\Temp\data_hub_sina_status.log'
$alertPy = 'C:\项目\老田的AI助手\news_collector\alert_fail_wrap.py'

$argsList = @(
    '-X', 'utf8', '-m', 'tools.data_hub', 'collect',
    '--adapter', 'sina', '--dataset', 'sh600000,sz000001'
)

if ($DryRun) {
    Write-Output ('DRYRUN py=' + $py + ' args=' + ($argsList -join ' '))
    exit 0
}

$stamp = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')
Add-Content -Path $log -Value ('start ' + $stamp) -Encoding ascii

try {
    $p = Start-Process -FilePath $py -ArgumentList $argsList -WorkingDirectory $root `
        -RedirectStandardOutput $out -RedirectStandardError $err `
        -PassThru -Wait -WindowStyle Hidden
    $rc = $p.ExitCode
} catch {
    Add-Content -Path $log -Value ('spawn_error ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss') + ' ' + $_.Exception.Message) -Encoding ascii
    exit 2
}

$tail = ''
if (Test-Path $out) {
    $tail = (Get-Content $out -Raw -Encoding UTF8 -ErrorAction SilentlyContinue)
    if ($tail) { $tail = $tail -replace "`r?`n", ' ' }
    if ($tail) { $tail = $tail.Substring(0, [Math]::Min(200, $tail.Length)) }
}
Add-Content -Path $log -Value ('exit=' + $rc + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss') + ' out=' + $tail) -Encoding ascii

if ($rc -ne 0) {
    if (Test-Path $alertPy) {
        & $py -X utf8 $alertPy data_hub_sina_collect $rc $log 1>$null 2>$null
    }
}
exit $rc
