# DataHubCollect daily wrapper  (2026-11-24)
#
# 背景：data_hub 的 collect 闭环只有 guba 一条在跑；eastmoney / sina 的水位停在
#   2026-11-05（19 天没动）。本脚本把取数恢复成每日调度。
#
# 2026-11-24 二改：加 -Adapter / -Datasets 参数，让同一个脚本既能跑 sina 快照，
#   也能跑 guba 帖子流。**不给参数时默认 sina**，保住已注册的 DataHubCollectSina
#   任务（它的 args 里不传参，行为必须与改动前完全一致）。
#
# eastmoney 为什么不在本任务里：它的两个 API 域在本机被连接重置 ——
#   push2his.eastmoney.com / push2.eastmoney.com 均报「基础连接已经关闭: 连接被意外关闭」，
#   direct 与 env 两种出口策略都试过（见 tools/data_hub/net.py），而
#   quote.eastmoney.com 网页域 200、hq.sinajs.cn 200、api.tushare.pro 200。
#   属出口侧阻断，不是代码问题；代码与调度路径已就绪，出口恢复后加一行即可。
#
# guba 为什么排在 08:20（而不是沿用 GubaCrawl 的 17:50/20:30/22:30）：
#   deliverables/2026-11-12_GubaCrawl慢性失败根因_v1.md 实证 —— 东财股吧在
#   17:50–22:33 窗口对本机 IP/UA 施加软限流（HTTP 200 但页面无 article_list，
#   10/10 失败原因全是 no_marker），白天同 UA 同 URL 探测全通。
#   那三个 Disabled 任务正是排在限流窗口里，所以长期 rc=2。
#
# 解释器必须是 Python311：py312 的 site-packages 里有
#   __editable__.zhice_os_v2-0.1.0.pth，把 ...\zhice-os-v2...\code\src 注入 sys.path，
#   于是 `import tools` 命中 zhice 的同名包，
#   `python -m tools.data_hub` 直接 No module named tools.data_hub（实测）。
#
# 三铁律（同 start_guba_crawl.ps1）：python 的 stdout / stderr 分文件、
#   状态日志只用 ASCII 时间戳行、rc != 0 交给统一的 alert_fail_wrap。
#
# 退出码语义：0 = 全部数据集写入成功或上游无新行（no_new）；1 = 任一取数/校验失败；
#   2 = 脚本自身异常。
#
param(
    [switch]$DryRun,
    [string]$Adapter = 'sina',
    [string]$Datasets = 'sh600000,sz000001'
)

$ErrorActionPreference = 'Continue'

$root = 'C:\项目\老田的AI助手'
$py = 'C:\Program Files\Python311\python.exe'
$log = 'C:\Temp\data_hub_collect_status.log'
$alertPy = 'C:\项目\老田的AI助手\news_collector\alert_fail_wrap.py'
$stamp = [guid]::NewGuid().ToString('N').Substring(0, 8)

# 2026-11-24 修正：**只有 guba 才按逗号拆**。
#   sina 的 dataset 本身就是「一次请求多票」的写法（--dataset "sh600000,sz000001"），
#   拆开会变成两次单票请求，并把落盘目录从 sina\sh600000,sz000001 变成
#   sina\sh600000 + sina\sz000001（实测踩到，已清理误建目录）。
$split = ($Adapter -eq 'guba')
if ($split) {
    $list = @($Datasets.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
} else {
    $list = @($Datasets.Trim())
}

if ($DryRun) {
    Write-Output ('DRYRUN py=' + $py + ' adapter=' + $Adapter + ' datasets=' + ($list -join '|'))
    exit 0
}

$worst = 0
foreach ($ds in $list) {
    $out = 'C:\Temp\data_hub_' + $Adapter + '_' + $stamp + '.out'
    $err = 'C:\Temp\data_hub_' + $Adapter + '_' + $stamp + '.err'
    $argsList = @('-X','utf8','-m','tools.data_hub','collect','--adapter',$Adapter,'--dataset',$ds)
    Add-Content -Path $log -Value ('start ' + $Adapter + ':' + $ds + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')) -Encoding ascii
    try {
        $p = Start-Process -FilePath $py -ArgumentList $argsList -WorkingDirectory $root `
            -RedirectStandardOutput $out -RedirectStandardError $err `
            -PassThru -Wait -WindowStyle Hidden
        $rc = $p.ExitCode
    } catch {
        Add-Content -Path $log -Value ('spawn_error ' + $Adapter + ':' + $ds + ' ' + $_.Exception.Message) -Encoding ascii
        $rc = 2
    }
    $tail = ''
    if (Test-Path $out) {
        $t = Get-Content $out -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
        if ($t) { $t = $t -replace "`r?`n", ' '; $tail = $t.Substring(0, [Math]::Min(200, $t.Length)) }
    }
    Add-Content -Path $log -Value ('exit=' + $rc + ' ' + $Adapter + ':' + $ds + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss') + ' out=' + $tail) -Encoding ascii
    if ($rc -ne 0 -and $rc -gt $worst) { $worst = $rc }
}

if ($worst -ne 0 -and (Test-Path $alertPy)) {
    & $py -X utf8 $alertPy ('data_hub_' + $Adapter + '_collect') $worst $log 1>$null 2>$null
}
exit $worst
