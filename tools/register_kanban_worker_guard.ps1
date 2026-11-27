# kanban worker 心跳看护 —— 计划任务注册器
#
# 说明：计划任务增删属 L2，默认 dry-run；加 -Apply 才真正注册。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_kanban_worker_guard.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_kanban_worker_guard.ps1 -Apply
#   powershell -NoProfile -ExecutionPolicy Bypass -File register_kanban_worker_guard.ps1 -Remove -Apply

param([switch]$Apply, [switch]$Remove)

$ErrorActionPreference = 'Stop'

$name   = 'Hermes-KanbanWorkerGuard'
$root   = 'C:\项目\老田的AI助手'
$script = Join-Path $root 'tools\kanban_worker_guard.py'
$python = 'C:\Program Files\Python311\python.exe'
$logDir = 'C:\Temp'

function Say($m) { Write-Output $m }

Say '=== kanban worker 心跳看护 注册器 ==='
Say "  任务名   : $name"
Say "  脚本     : $script"
Say "  python   : $python"
Say "  模式     : $(if($Apply){'APPLY（会写入）'}else{'DRY-RUN（只看不写）'})"
Say "  动作     : $(if($Remove){'REMOVE'}else{'REGISTER'})"
Say ''

if (-not (Test-Path $script)) { throw "✗ 脚本不存在: $script" }
if (-not (Test-Path $python)) { throw "✗ python 不存在: $python" }

# 环境变量：HERMES_HOME 必须显式（否则写 LOCALAPPDATA 的库，gateway 看不到）
$envArgs = 'HERMES_HOME=C:\Users\t\.hermes'
$argStr  = "-X utf8 `"$script`" --apply --stall 180"

if ($Remove) {
    $exist = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $exist) { Say "  （任务不存在，无需删除）"; exit 0 }
    Say "  现存任务 State=$($exist.State)"
    if ($Apply) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Say "  ✓ 已删除"
    } else {
        Say "  [dry-run] 将执行 Unregister-ScheduledTask -TaskName $name"
    }
    exit 0
}

# 触发器：每 5 分钟，无限期
# RepetitionDuration 不能用 [TimeSpan]::MaxValue —— 它会生成
# P99999999DT23H59M59S，超出 Task Scheduler 范围并报
# "The task XML contains a value which is incorrectly formatted or out of range."
# 用 10 年（P3650D）表示"实际无限期"。
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5) `
    -RepetitionDuration (New-TimeSpan -Days 3650)

$action = New-ScheduledTaskAction -Execute $python -Argument $argStr -WorkingDirectory $root

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Say '  --- 将注册的定义 ---'
Say "  触发器   : 每 5 分钟重复，无期限"
Say "  动作     : $python $argStr"
Say "  工作目录 : $root"
Say "  环境     : $envArgs"
Say "  设置     : MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT10M"
Say ''

$exist = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($exist) {
    Say "  ⚠ 同名任务已存在（State=$($exist.State)），-Apply 会覆盖"
}

if (-not $Apply) {
    Say '  [dry-run] 未写入。加 -Apply 才会真正注册。'
    Say ''
    Say '  真注册:'
    Say "    powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Apply"
    exit 0
}

Register-ScheduledTask -TaskName $name `
    -Trigger $trigger -Action $action -Settings $settings -Principal $principal `
    -Description 'kanban worker 心跳看护：gateway 被外部强杀导致 worker 僵尸时自动 reclaim（AI1 2026-11-27）' `
    -Force | Out-Null

$t = Get-ScheduledTask -TaskName $name
$i = $t | Get-ScheduledTaskInfo
Say "  ✓ 已注册"
Say "    State    : $($t.State)"
Say "    NextRun  : $($i.NextRunTime.ToString('MM-dd HH:mm:ss'))"
Say "    时限     : $($t.Settings.ExecutionTimeLimit)"
Say "    多重实例 : $($t.Settings.MultipleInstances)"
Say ''
Say '  验证（等 6 分钟后）:'
Say "    Get-ScheduledTaskInfo -TaskName $name | Select-Object LastRunTime,LastTaskResult"
Say "    Get-Content C:\Temp\kanban_worker_guard.log -Tail 20"
