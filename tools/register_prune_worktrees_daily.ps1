# PruneWorktreesDaily —— 每日 04:20 自动回收已完成 worktree / 已合并分支 的注册器
#
# 背景：tools/devtask.py 的 prune 判据早就写好了（--dry-run 实测：候选回收 3 个 done 且
# 干净的 worktree、候选删 8 个已合并分支；拒绝 8 个，其中 4 个 TTL-RED），但**没有任何
# 计划任务在跑它**，全靠人记得。本脚本把「每日 prune --apply」挂进 Task Scheduler。
#
# 为什么包一层 run_prune_worktrees_daily.py 再挂：
#   计划任务用 pythonw + hidden_launch 拉起，子进程 stdout 没有去处；而 prune 的全部
#   判据（候选 / 拒绝 / TTL-RED / [DONE] / [FAIL]）都只在 stdout 里。包装器负责把输出
#   原样落盘到 C:\Temp\prune_worktrees_daily.log 并打一行可机检的汇总，这是事后判断
#   「它到底有没有真跑」的唯一依据。
#
# 安全纪律（写死在包装器里，不接受覆盖）：
#   · 只跑 `devtask.py prune --apply --all`，不加任何其它参数；
#   · 不手工删任何目录，删除全部由 devtask 判据决定；
#   · doing / 工作树脏 / 分支未合并 一律 SKIP —— TTL-RED 的 C2-W2、C2-W4-D1、
#     .oh-locks、backups 都在其中（前两个是 doing 且分别有 78 / 123 个未提交项）；
#   · DEVTOOL_WT_TTL_HOURS / DEVTOOL_MAX_WORKTREES 只读记录，绝不修改（治理参数，改要单独批）。
#
# 时间为什么是 04:20：避开 02:30 夜间测试、03:00 备份、17:40 复盘、21:10 派单。
#
# 口径：计划任务增删属 L2，默认 dry-run；-Apply 才真正注册；-Remove -Apply 才是卸载。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_prune_worktrees_daily.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_prune_worktrees_daily.ps1 -Apply
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_prune_worktrees_daily.ps1 -Remove -Apply
param([switch]$Apply, [switch]$Remove,
      [ValidateSet('Interactive', 'S4U')][string]$LogonType = 'Interactive')

$ErrorActionPreference = 'Stop'

$name     = 'PruneWorktreesDaily'
$root     = 'C:\项目\老田的AI助手'
$script   = Join-Path $root 'tools\run_prune_worktrees_daily.py'
$pyw      = 'C:\Program Files\Python311\pythonw.exe'
$py       = 'C:\Program Files\Python311\python.exe'
$launcher = 'C:\项目\_vault\task_hidden_fix_20261027\hidden_launch.py'
$logPath  = 'C:\Temp\prune_worktrees_daily.log'
$argStr   = "-X utf8 `"$launcher`" `"$py`" -X utf8 `"$script`""
$desc     = '每日 04:20 仓治理：devtask.py prune --apply --all（回收 done+干净 worktree / 删已合并分支；doing/脏/未合并一律 SKIP，TTL-RED 只标注）AI1 2026-11-30 t13'

function Say($m) { Write-Output $m }

Say '=== PruneWorktreesDaily 注册器 ==='
Say "  任务名   : $name"
Say "  模式     : $(if($Apply){'APPLY（会写入）'}else{'DRY-RUN（只看不写）'})"
Say "  动作     : $(if($Remove){'REMOVE（卸载）'}else{'REGISTER（注册）'})"
Say ''
Say '  --- 将注册的完整定义 ---'
Say "  触发器   : 每天 04:20（避开 02:30 夜间测试 / 03:00 备份 / 17:40 复盘 / 21:10 派单）"
Say "  执行     : $pyw"
Say "  参数     : $argStr"
Say "  工作目录 : $root"
Say "  身份     : $env:USERNAME / $LogonType / Limited"
Say "  设置     : MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT30M, StartWhenAvailable=True"
Say "  日志     : $logPath（每次追加：命令 / 全量 prune 输出 / 「候选 N / 回收 M / 拒绝 X（TTL-RED K）」/ rc）"
Say "  描述     : $desc"
Say ''
Say "  为什么 StartWhenAvailable=True：prune 是幂等清理，错过 04:20 在下次开机补跑无害；"
Say "            这与 MeetingToDispatch（补跑会跨日期，需 state 去重）不同，单独判断。"
Say ''
Say '  --- 等价 PowerShell ---'
Say "  Register-ScheduledTask -TaskName '$name' -Trigger (New-ScheduledTaskTrigger -Daily -At 04:20) -Action (New-ScheduledTaskAction -Execute '$pyw' -Argument '$argStr' -WorkingDirectory '$root') -Settings (New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -StartWhenAvailable) -Principal (New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType $LogonType -RunLevel Limited) -Force"
Say ''
Say '  --- 回滚（卸载）命令 ---'
Say "  powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Remove -Apply"
Say "  或直接：Unregister-ScheduledTask -TaskName '$name' -Confirm:`$false"
Say ''

if (-not (Test-Path $script))   { throw "脚本不存在: $script" }
if (-not (Test-Path $pyw))      { throw "pythonw 不存在: $pyw" }
if (-not (Test-Path $py))       { throw "python 不存在: $py" }
if (-not (Test-Path $launcher)) { throw "hidden_launch.py 不存在: $launcher" }

if ($Remove) {
    $exist = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $exist) { Say "  （任务不存在，无需删除）"; exit 0 }
    Say "  现存任务 State=$($exist.State)"
    if ($Apply) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Say "  OK 已卸载（回滚点：重跑本脚本 -Apply 即可恢复）"
    } else {
        Say "  [dry-run] 将执行 Unregister-ScheduledTask -TaskName '$name' -Confirm:`$false"
    }
    exit 0
}

# 明天 04:20 作为 StartBoundary（Daily 触发器；今天 04:20 已过，避免注册即补跑）
$at = (Get-Date).Date.AddDays(1).AddHours(4).AddMinutes(20)
$trigger  = New-ScheduledTaskTrigger -Daily -At $at
$action   = New-ScheduledTaskAction -Execute $pyw -Argument $argStr -WorkingDirectory $root
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType $LogonType -RunLevel Limited

Say "  StartBoundary: $($at.ToString('yyyy-MM-dd HH:mm:ss'))"

$exist = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($exist) { Say "  ⚠ 同名任务已存在（State=$($exist.State)），-Apply 会 -Force 覆盖" }

if (-not $Apply) {
    Say ''
    Say '  [dry-run] 未写入。加 -Apply 才会真正注册。'
    Say "  真注册: powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Apply"
    exit 0
}

Register-ScheduledTask -TaskName $name -Trigger $trigger -Action $action `
    -Settings $settings -Principal $principal -Description $desc -Force | Out-Null

$t = Get-ScheduledTask -TaskName $name
$i = $t | Get-ScheduledTaskInfo
Say ''
Say '  OK 已注册'
Say "    State      : $($t.State)"
Say "    StartBound : $($t.Triggers[0].StartBoundary)"
Say "    NextRunTime: $($i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss'))"
Say "    多重实例   : $($t.Settings.MultipleInstances)"
Say "    时限       : $($t.Settings.ExecutionTimeLimit)"
Say "    补跑       : StartWhenAvailable=$($t.Settings.StartWhenAvailable)"
Say ''
Say '  验证：'
Say "    Get-ScheduledTask -TaskName '$name' | Select-Object TaskName,State"
Say "    Get-ScheduledTaskInfo -TaskName '$name' | Select-Object NextRunTime,LastTaskResult"
Say "    Start-ScheduledTask -TaskName '$name'; Get-Content $logPath -Tail 30"
