# DataHubAudit daily wrapper  (2026-11-24)
#
# 背景：data_hub 的 probe（探活）与 govern（三方对账）从来没有调度 ——
#   reports/data_hub 里 govern/probe 报告的生成时刻在 08:22–08:53 之间漂移，
#   且 2026-11-16 整天缺失，说明一直靠人工/会话手工跑。本脚本把三步串成每日一次。
#
# 三步（前一步失败不影响后一步，但总体 rc 取最坏值）：
#   1 check         登记表校验（不出网，毫秒级）
#   2 probe --live  真探活（出网，约 20-60s），产出 reports/data_hub/probe_<ts>.{jsonl,md}
#   3 govern --report  三方对账，产出 reports/data_hub/govern_<ts>.{json,md}
#   4 emit_data_ready 数据到达广播 public.v2_data_ready（2026-12-04 t3 加，非阻断；
#                     脚本在 zerobound-kg\factor_proto\tools，DSN 由它自己读 .env.local）
#
# 解释器固定 Python311：py312 的 __editable__.zhice_os_v2-0.1.0.pth 把 zhice 的
#   code\src 注入 sys.path，import tools 命中同名包，
#   `python -m tools.data_hub` 报 No module named tools.data_hub（实测）。
#
# 退出码：0 = 三步都成功（probe 静态体检可能因既有登记问题返回 1，
#          这一项按「告警不阻断」处理，记在日志里）；1 = 至少一步失败；2 = 脚本自身异常。
#
param(
    [switch]$DryRun,
    [switch]$SkipLive
)

$ErrorActionPreference = 'Continue'

$root = 'C:\项目\老田的AI助手'
$py = 'C:\Program Files\Python311\python.exe'
$log = 'C:\Temp\data_hub_audit_status.log'
$alertPy = 'C:\项目\老田的AI助手\news_collector\alert_fail_wrap.py'
$stamp = [guid]::NewGuid().ToString('N').Substring(0, 8)

$steps = @(
    @{ name = 'check';          args = @('-X','utf8','-m','tools.data_hub','check');                block = $true  },
    @{ name = 'probe';          args = @('-X','utf8','-m','tools.data_hub','probe','--live');        block = $false },
    @{ name = 'govern';         args = @('-X','utf8','-m','tools.data_hub','govern','--report');     block = $true  }
    @{ name = 'requests';       args = @('-X','utf8','-m','tools.data_hub','requests');           block = $false }
    @{ name = 'emit_ready';    args = @('-X','utf8','C:\项目\zerobound-kg\factor_proto\tools\emit_data_ready.py','--by','datahub-audit'); block = $false }
)
if ($SkipLive) {
    $steps = @($steps | Where-Object { $_.name -ne 'probe' })
}

if ($DryRun) {
    foreach ($s in $steps) {
        Write-Output ('DRYRUN step=' + $s.name + ' args=' + ($s.args -join ' ') + ' block=' + $s.block)
    }
    exit 0
}

$worst = 0
foreach ($s in $steps) {
    $out = 'C:\Temp\data_hub_audit_' + $s.name + '_' + $stamp + '.out'
    $err = 'C:\Temp\data_hub_audit_' + $s.name + '_' + $stamp + '.err'
    Add-Content -Path $log -Value ('start ' + $s.name + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')) -Encoding ascii
    try {
        $p = Start-Process -FilePath $py -ArgumentList $s.args -WorkingDirectory $root `
            -RedirectStandardOutput $out -RedirectStandardError $err `
            -PassThru -Wait -WindowStyle Hidden
        $rc = $p.ExitCode
    } catch {
        Add-Content -Path $log -Value ('spawn_error ' + $s.name + ' ' + $_.Exception.Message) -Encoding ascii
        $rc = 2
    }
    $tail = ''
    if (Test-Path $out) {
        $t = Get-Content $out -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
        if ($t) { $t = $t -replace "`r?`n", ' '; $tail = $t.Substring(0, [Math]::Min(180, $t.Length)) }
    }
    Add-Content -Path $log -Value ('exit=' + $rc + ' step=' + $s.name + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss') + ' out=' + $tail) -Encoding ascii

    if ($rc -ne 0) {
        # probe 的 rc=1 是「静态体检发现登记问题」，属告警不阻断（历史已知：xtcloud 无 probe url）
        if ($s.name -eq 'probe') {
            Add-Content -Path $log -Value ('warn step=probe static_issues rc=' + $rc + ' (非阻断)') -Encoding ascii
        } elseif (-not $s.block) {
            Add-Content -Path $log -Value ('warn step=' + $s.name + ' rc=' + $rc + ' (非阻断)') -Encoding ascii
        } elseif ($rc -gt $worst) {
            $worst = $rc
        }
    }
}

Add-Content -Path $log -Value ('done worst=' + $worst + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')) -Encoding ascii
if ($worst -ne 0 -and (Test-Path $alertPy)) {
    & $py -X utf8 $alertPy data_hub_audit $worst $log 1>$null 2>$null
}
exit $worst
