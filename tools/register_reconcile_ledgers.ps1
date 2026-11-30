# ReconcileDispatchLedgers —— 每日 07:20 账本对账计划任务注册器
#
# 干什么：把 kanban / devtask 的结果回流到派单账本 work/p1/dispatch_queue.jsonl。
#   自动 = 只补写 ref_task（幂等、可重复、不改业务状态）
#   不自动 = 把卡改成 done/rejected（那要人判：例 D-20261129-002 kanban=done 但黄忠验收
#            REJECT，自动关单会把质量问题藏起来）→ 只出清单 + 一条飞书汇总
#
# 为什么 07:20：早于 08:30 看板（看板要读补好的账本），晚于 06:00 催办
#   （催办事件属旁注，对账按「最后一次推进状态的事件」算卡住时长，两者不冲突）。
#
# 口径：计划任务增删属 L2 运维操作。本脚本默认 dry-run（只打印将注册的完整定义），
#       加 -Apply 才真正注册；-Remove 配合 -Apply 才是卸载。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_reconcile_ledgers.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_reconcile_ledgers.ps1 -Apply
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_reconcile_ledgers.ps1 -Remove -Apply
#
# 为什么这样包：
#   · exec 用 pythonw.exe + hidden_launch.py 包住 python.exe —— 无窗口，且 hidden_launch
#     会等子进程结束并返回真实退出码，Task Scheduler 的 Last Result 才有意义。
#   · 任务里带 --apply：补 ref_task 是本任务唯一被授权的写动作；它是幂等的，
#     重复跑不会多写事件（第二次跑零新增）。
#   · StartWhenAvailable=True：对账幂等，错过 07:20 就补跑，不会重复造成副作用。
param([switch]$Apply, [switch]$Remove,
      [ValidateSet('Interactive', 'S4U')][string]$LogonType = 'Interactive')

$ErrorActionPreference = 'Stop'

$name     = 'ReconcileDispatchLedgers'
$root     = 'C:\项目\老田的AI助手'
$script   = Join-Path $root 'tools\reconcile_dispatch_ledgers.py'
$pyw      = 'C:\Program Files\Python311\pythonw.exe'
$py       = 'C:\Program Files\Python311\python.exe'
$launcher = 'C:\项目\_vault\task_hidden_fix_20261027\hidden_launch.py'
$logPath  = 'C:\Temp\reconcile_dispatch_ledgers.log'
$argStr   = "-X utf8 `"$launcher`" `"$py`" -X utf8 `"$script`" --apply --log `"$logPath`""
$desc     = '每日 07:20 账本对账：kanban/devtask 结果回流补写 ref_task（幂等，不改状态）；可关单/卡住只出清单+飞书汇总，等人确认（AI1 2026-11-30 t28）'

function Say($m) { Write-Output $m }

Say '=== ReconcileDispatchLedgers 注册器 ==='
Say "  任务名   : $name"
Say "  模式     : $(if($Apply){'APPLY（会写入）'}else{'DRY-RUN（只看不写）'})"
Say "  动作     : $(if($Remove){'REMOVE（卸载）'}else{'REGISTER（注册）'})"
Say ''
Say '  --- 将注册的完整定义 ---'
Say "  触发器   : 每日 07:20"
Say "  执行     : $pyw"
Say "  参数     : $argStr"
Say "  工作目录 : $root"
Say "  身份     : $env:USERNAME / $LogonType / Limited"
Say "  设置     : MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT15M, StartWhenAvailable=True"
Say "  日志     : $logPath（脚本自写）+ 任务自身输出"
Say "  边界     : 只补 ref_task；done/rejected 一律不写（改状态归人）"
Say "  描述     : $desc"
Say ''
Say '  --- 等价 PowerShell ---'
Say "  Register-ScheduledTask -TaskName '$name' -Trigger (New-ScheduledTaskTrigger -Daily -At 07:20) -Action (New-ScheduledTaskAction -Execute '$pyw' -Argument '$argStr' -WorkingDirectory '$root') -Settings (New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -StartWhenAvailable) -Principal (New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType $LogonType -RunLevel Limited) -Force"
Say ''
Say '  --- 回滚（卸载）命令 ---'
Say "  powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Remove -Apply"
Say ''
Say "  身份口径：Interactive 只在 $env:USERNAME 已登录时触发（本机常驻登录，与既有任务一致，不需要管理员）；"
Say '            S4U 需要管理员提权，本会话做不到。'
Say ''

if (-not (Test-Path $script))   { throw "脚本不存在: $script" }
if (-not (Test-Path $pyw))      { throw "pythonw 不存在: $pyw" }
if (-not (Test-Path $py))       { throw "python 不存在: $py" }
if (-not (Test-Path $launcher)) { throw "hidden_launch.py 不存在: $launcher" }

if ($Remove) {
    $exist = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $exist) { Say '  （任务不存在，无需删除）'; exit 0 }
    Say "  现存任务 State=$($exist.State)"
    if ($Apply) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Say '  OK 已卸载（回滚点：重跑本脚本 -Apply 即可恢复）'
    } else {
        Say "  [dry-run] 将执行 Unregister-ScheduledTask -TaskName '$name' -Confirm:`$false"
    }
    exit 0
}

$at = Get-Date -Hour 7 -Minute 20 -Second 0
if ((Get-Date) -ge $at) { $at = $at.AddDays(1) }
$trigger  = New-ScheduledTaskTrigger -Daily -At $at
$action   = New-ScheduledTaskAction -Execute $pyw -Argument $argStr -WorkingDirectory $root
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -StartWhenAvailable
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
Say ''
Say '  验证：'
Say "    Get-ScheduledTask -TaskName '$name' | Select-Object TaskName,State"
Say "    Get-ScheduledTaskInfo -TaskName '$name' | Select-Object NextRunTime,LastTaskResult"
Say "    Start-ScheduledTask -TaskName '$name'; Get-Content $logPath -Tail 20"
