# MeetingToDispatch-1750 —— 工作日 21:10「复盘 → 建卡 → 批 → 建单」计划任务注册器
#
# 时间为什么是 21:10（原排 17:50 是错的）：
#   本任务吃 work/council/review_YYYYMMDD.md（关羽晚会复盘），实测生成时刻
#   11-23 20:47:35 / 11-24 20:49:09 / 11-26 20:50:05 / 11-27 20:47:49 /
#   11-28 20:48:02 / 11-29 20:50:49，文件首行自述「生成 … 20:51 CST」。
#   17:50 触发时文件必然不存在（包装器会 exit 3 报红，而不是空跑）。
#   21:10 = 产出后约 20 分钟余量。任务名保留 MeetingToDispatch-1750（改名会断掉
#   既有引用），实际触发 21:10，描述里写明。
#
# StartWhenAvailable 本次**开启**（与 LegionDailyReview 刻意不同）：
#   · LegionDailyReview 错过可以第二天补（每席位日报有历史）；
#   · 本任务是「当天复盘 → 当天建卡」，错过 21:10 就丢了当天决议，所以要在
#     下次开机/登录时补触发。补触发时「今天」已是第二天，包装器会按 state 文件
#     回看 7 天，取最近一份未处理过的复盘补跑（见 --state / CATCHUP_DAYS）。
#
# 口径：计划任务增删属 L2 运维操作。本脚本默认 dry-run（只打印将注册的完整定义），
#       加 -Apply 才真正注册；-Remove 配合 -Apply 才是卸载。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_meeting_dispatch_1750.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_meeting_dispatch_1750.ps1 -Apply
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_meeting_dispatch_1750.ps1 -Remove -Apply
#
# 为什么这样包：
#   · exec 用 pythonw.exe + hidden_launch.py 包住 python.exe —— 无窗口，且 hidden_launch
#     会等子进程结束并把它的退出码返回，Task Scheduler 的 Last Result 才是真语义
#     （直接 pythonw 立刻返回会让 LastTaskResult 永远 0，红绿失真）。
#   · 复盘文件名每天不同（work/council/review_YYYYMMDD.md），由包装脚本按当天日期拼；
#     当天没产出 → exit 3 报红（不再静默跳过），补跑由包装器回看 7 天承担。
#   · 归因闸：Task Scheduler 没有 per-task 环境变量字段，AGENT_NAME 由包装脚本
#     setdefault 兜底（缺则补 A0），子进程按承接席码逐卡覆盖 —— 不能只靠上游传。
param([switch]$Apply, [switch]$Remove, [switch]$CodeCards,
      [ValidateSet('Interactive', 'S4U')][string]$LogonType = 'Interactive')

$ErrorActionPreference = 'Stop'

$name     = 'MeetingToDispatch-1750'
$root     = 'C:\项目\老田的AI助手'
$script   = Join-Path $root 'tools\run_meeting_dispatch_daily.py'
$pyw      = 'C:\Program Files\Python311\pythonw.exe'
$py       = 'C:\Program Files\Python311\python.exe'
$launcher = 'C:\项目\_vault\task_hidden_fix_20261027\hidden_launch.py'
$logPath  = 'C:\Temp\meeting_dispatch_daily.log'
$argStr   = "-X utf8 `"$launcher`" `"$py`" -X utf8 `"$script`""
# -CodeCards：把「带 allowed_paths 的动作」建成代码单（默认不加；加了才在任务参数里出现）
if ($CodeCards) { $argStr = $argStr + ' --code-cards' }
$desc     = '工作日 21:10 自动派单：复盘 review_YYYYMMDD.md（关羽晚会复盘约 20:51 产出）→ 建卡 → 批(L1/L2,A0) → dispatch --devtask；缺文件 exit 3 报红，StartWhenAvailable 开启以便错过时补跑（AI1 2026-11-30 t11/t25）'

function Say($m) { Write-Output $m }

Say '=== MeetingToDispatch-1750 注册器 ==='
Say "  任务名   : $name"
Say "  模式     : $(if($Apply){'APPLY（会写入）'}else{'DRY-RUN（只看不写）'})"
Say "  动作     : $(if($Remove){'REMOVE（卸载）'}else{'REGISTER（注册）'})"
Say ''
Say '  --- 将注册的完整定义 ---'
Say "  触发器   : 每周 周一~周五 21:10（DaysOfWeek 位掩码应为 62）"
Say "  执行     : $pyw"
Say "  参数     : $argStr"
Say "  工作目录 : $root"
Say "  身份     : $env:USERNAME / $LogonType / Limited"
Say "  设置     : MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT20M, StartWhenAvailable=True"
Say "  日志     : $logPath"
Say "  归因     : 包装脚本 setdefault AGENT_NAME（缺则补 A0，逐卡按承接席码覆盖）"
Say "  代码单   : $(if($CodeCards){'--code-cards 已加入任务参数（带 allowed_paths 的动作建代码单）'}else{'未加 --code-cards（全部退 report）'})"
Say "  描述     : $desc"
Say ''
Say "  时间口径：复盘文件实测 20:47~20:51 产出，21:10 留 ~20 分钟余量（原 17:50 时文件必然不存在）。"
Say "  补跑口径：StartWhenAvailable=True —— 错过 21:10 时下次开机补触发；包装器按 state 文件"
Say "            回看 7 天取最近一份未处理复盘补跑（C:\Temp\meeting_dispatch_daily_state.json）。"
Say ''
Say "  身份口径：Interactive = 只在 $env:USERNAME 已登录时触发（本机常驻登录，与既有"
Say "            Hermes-KanbanWorkerGuard 等任务一致，**不需要管理员**即可注册）。"
Say "            S4U = 不登录也跑，但创建 S4U 任务需要管理员提权，本会话做不到；"
Say "            需要时用管理员 PowerShell：register_meeting_dispatch_1750.ps1 -Apply -LogonType S4U"
Say ''
Say '  --- 等价 PowerShell ---'
Say "  Register-ScheduledTask -TaskName '$name' -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 21:10) -Action (New-ScheduledTaskAction -Execute '$pyw' -Argument '$argStr' -WorkingDirectory '$root') -Settings (New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -StartWhenAvailable) -Principal (New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType $LogonType -RunLevel Limited) -Force"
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

# StartBoundary：今天 21:10 还没到就用今天，过了就顺延一天（周掩码会自动跳过周末）
$at = Get-Date -Hour 21 -Minute 10 -Second 0
if ((Get-Date) -ge $at) { $at = $at.AddDays(1) }
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $at
$action  = New-ScheduledTaskAction -Execute $pyw -Argument $argStr -WorkingDirectory $root
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -StartWhenAvailable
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
Say "    DaysOfWeek : $($t.Triggers[0].DaysOfWeek)"
Say "    StartBound : $($t.Triggers[0].StartBoundary)"
Say "    NextRunTime: $($i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss'))"
Say "    多重实例   : $($t.Settings.MultipleInstances)"
Say "    时限       : $($t.Settings.ExecutionTimeLimit)"
Say ''
Say '  验证：'
Say "    Get-ScheduledTask -TaskName '$name' | Select-Object TaskName,State"
Say "    Get-ScheduledTaskInfo -TaskName '$name' | Select-Object NextRunTime,LastTaskResult"
Say "    Start-ScheduledTask -TaskName '$name'; Get-Content $logPath -Tail 20"
