# EnsureDailyReview —— 每日 20:56 复盘缺失看护（重排 guanyu 的 cron job）
#
# 背景：2026-11-30 20:45 的关羽晚会复盘因 `Hermes can't reach the model provider` 失败一次，
# 当晚再无机会 → work/council/review_20261130.md 没产出 → 21:10 的 MeetingToDispatch-1750
# 拿空输入 exit 3 → 整条派单链空转一天。hermes 自带的重试阶梯认不出 Hermes 自己包装的
# 那句错误文本，所以在**不改 hermes 源码**的前提下做外部看护（老田批准的 B 方案）。
#
# 时间为什么是 20:56：20:45 的复盘留 11 分钟窗口；21:10 的派单要求文件在 21:10 前就位。
#   重排后 job 的 next_run_at = now+60s ⇒ 20:57 左右重新触发；一次复盘实测 2~6 分钟，
#   20:57 + 6 ≈ 21:03，仍早于 21:10。
#
# 为什么 StartWhenAvailable=False（与 PruneWorktreesDaily 相反）：
#   这个看护按「当天」判断。若机器 20:56 关机、次日开机才补跑，它会拿**第二天**的日期去
#   判断，把无关的一天推起来；错过当晚的正确处置是「让人看见 21:10 那次红」，而不是乱重排。
#
# 工具本身默认 dry-run；本任务参数里显式带 --apply（否则装了个永远不动的看护）。
# 日志：C:\Temp\ensure_daily_review.log，每次跑一行可机检汇总：
#   结果=<noop:…|rearmed|skipped:…> date=YYYYMMDD retries=N next_run=…
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_ensure_daily_review.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_ensure_daily_review.ps1 -Apply
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_ensure_daily_review.ps1 -Remove -Apply
param([switch]$Apply, [switch]$Remove,
      [ValidateSet('Interactive', 'S4U')][string]$LogonType = 'Interactive')

$ErrorActionPreference = 'Stop'

$name     = 'EnsureDailyReview'
$root     = 'C:\项目\老田的AI助手'
$script   = Join-Path $root 'tools\ensure_daily_review.py'
$pyw      = 'C:\Program Files\Python311\pythonw.exe'
$py       = 'C:\Program Files\Python311\python.exe'
$launcher = 'C:\项目\_vault\task_hidden_fix_20261027\hidden_launch.py'
$logPath  = 'C:\Temp\ensure_daily_review.log'
$argStr   = "-X utf8 `"$launcher`" `"$py`" -X utf8 `"$script`" --apply"
$desc     = '每日 20:56 检查当日复盘 work/council/review_YYYYMMDD.md；缺失则把 guanyu 的「复盘」job next_run_at 置 now+60s（state 回 scheduled、清 unreachable_retry），当日最多 2 次；停用/暂停一律不动（AI1 2026-12-01 t37）'

function Say($m) { Write-Output $m }

Say '=== EnsureDailyReview 注册器 ==='
Say "  任务名   : $name"
Say "  模式     : $(if($Apply){'APPLY（会写入）'}else{'DRY-RUN（只看不写）'})"
Say "  动作     : $(if($Remove){'REMOVE（卸载）'}else{'REGISTER（注册）'})"
Say ''
Say '  --- 将注册的完整定义 ---'
Say "  触发器   : 每天 20:56（20:45 复盘留 11 分钟窗口；21:10 派单要求文件先就位）"
Say "  执行     : $pyw"
Say "  参数     : $argStr"
Say "  工作目录 : $root"
Say "  身份     : $env:USERNAME / $LogonType / Limited"
Say "  设置     : MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT10M, StartWhenAvailable=False"
Say "  日志     : $logPath（每次一行：结果=<noop:…|rearmed|skipped:…> date=… retries=N next_run=…）"
Say "  描述     : $desc"
Say ''
Say "  补跑口径：StartWhenAvailable=False —— 这个看护按「当天」判断，次日补跑会拿错日期；"
Say "            错过当晚就让它红（21:10 那次会 exit 3，人能看见），不乱重排。"
Say "  安全闸   ：job enabled=False / state=paused / paused_reason 非空 → 一律不动（exit 4）；"
Say "            当日重排已达 2 次 → exit 5。工具默认 dry-run，本任务参数里带 --apply。"
Say ''
Say '  --- 等价 PowerShell ---'
Say "  Register-ScheduledTask -TaskName '$name' -Trigger (New-ScheduledTaskTrigger -Daily -At 20:56) -Action (New-ScheduledTaskAction -Execute '$pyw' -Argument '$argStr' -WorkingDirectory '$root') -Settings (New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)) -Principal (New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType $LogonType -RunLevel Limited) -Force"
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

# StartBoundary：今天 20:56 还没到就用今天，过了就顺延一天
$at = Get-Date -Hour 20 -Minute 56 -Second 0
if ((Get-Date) -ge $at) { $at = $at.AddDays(1) }
$trigger  = New-ScheduledTaskTrigger -Daily -At $at
$action   = New-ScheduledTaskAction -Execute $pyw -Argument $argStr -WorkingDirectory $root
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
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
Say "    Start-ScheduledTask -TaskName '$name'; Get-Content $logPath -Tail 20"
