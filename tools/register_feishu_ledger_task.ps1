# 飞书入站日账采集器：每小时跑一次 + 异常落 outbox（可审计）并尝试飞书告警。
#
# 背景（2026-11-21 t19）：
#   · 飞书入站被准入挡掉时，运行中的 adapter 会在 INFO 打 `[Feishu] DROP inbound event: reason=… chat=… msg=…`，
#     但**没人读、也过不了夜**；seen_ids 只有 24h 滚动窗，过期即不可补算。
#   · 这条 INFO 日志依赖一处本地补丁（patches/hermes-feishu-drop-info.patch）。补丁一丢，
#     "未解释"必须显示为「未知」而不是 0 —— 采集器已内置该自检（drop_line_missing / parse_rate）。
#
# 用法（默认 dry-run，不注册）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\register_feishu_ledger_task.ps1
#   ... -Apply      真正注册
#   ... -Verify     只看现状
#   ... -Unregister 注销
#
# 设计取舍：
#   · 用 pythonw.exe：无控制台窗口；输出不落 stdout，账本身落在 agent_platform/data/feishu_ledger/；
#   · 每小时一次：seen_ids 是 24h 滚动窗，1 小时粒度足够在 TTL 内落账；
#   · 不做 overlap：采集是只读快操作（<10s），加 -MultipleInstances IgnoreNew 防叠加；
#   · 告警走 agent_platform.notify.outbox（无 webhook 凭据时 queued，不假装发送）。

param(
    [switch]$Apply,
    [switch]$Verify,
    [switch]$Unregister
)

$ErrorActionPreference = 'Stop'
$TaskName   = 'Feishu-Ledger-Hourly'
$Repo       = 'C:\项目\老田的AI助手'
$Python     = 'C:\Program Files\Python311\pythonw.exe'
$Script     = Join-Path $Repo 'tools\feishu_inbound_ledger.py'
$ResultFile = Join-Path $Repo 'agent_platform\data\feishu_ledger\register_task.result'

function Write-Result([string]$Line) {
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $dir = Split-Path -Parent $ResultFile
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Add-Content -Path $ResultFile -Value "[$ts] $Line" -Encoding UTF8
    Write-Host "[$ts] $Line"
}

if (-not (Test-Path $Python)) { Write-Result "ERROR: pythonw 不存在: $Python"; exit 2 }
if (-not (Test-Path $Script)) { Write-Result "ERROR: 采集器不存在: $Script"; exit 2 }

# 动作：pythonw -X utf8 <script> --date today --alert
$ArgList = '-X utf8 "{0}" --date today --alert' -f $Script
$Action = New-ScheduledTaskAction -Execute $Python -Argument $ArgList -WorkingDirectory $Repo

# 触发器：每小时
$StartAt = (Get-Date).AddMinutes(5)
$StartAt = [datetime]::new($StartAt.Year, $StartAt.Month, $StartAt.Day, $StartAt.Hour, $StartAt.Minute, 0)
# 注意：[TimeSpan]::MaxValue 会序列化成 P99999999DT23H59M59S，被任务计划判为越界
# （Register-ScheduledTask 报 SCHED_E_INVALIDVALUE / 0x80041318）。
# 省略 -RepetitionDuration 即"无限重复"，效果相同且合法（2026-11-21 实测）。
$Trigger = New-ScheduledTaskTrigger -Once -At $StartAt `
    -RepetitionInterval (New-TimeSpan -Hours 1)

$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

$Task = New-ScheduledTask -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal

Write-Host ''
Write-Host '=== 计划任务定义（dry-run 预览）==='
Write-Host ("  任务名   : {0}" -f $TaskName)
Write-Host ("  执行     : {0}" -f $Python)
Write-Host ("  参数     : {0}" -f $ArgList)
Write-Host ("  工作目录 : {0}" -f $Repo)
Write-Host ("  触发器   : 每 1 小时（首次 {0:yyyy-MM-dd HH:mm}），无限重复（省略 Duration）" -f $StartAt)
Write-Host ("  设置     : StartWhenAvailable / IgnoreNew / 超时 10 分钟 / 电池不中断")
Write-Host ("  身份     : {0}\{1}  Interactive  Limited" -f $env:USERDOMAIN, $env:USERNAME)
Write-Host ''

if ($Verify) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Result ("Verify: 已注册 state={0} last={1} result={2}" -f `
            $existing.State, $info.LastRunTime, $info.LastTaskResult)
    } else {
        Write-Result 'Verify: 未注册'
    }
    exit 0
}

if ($Unregister) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Result "Unregister: 已注销 $TaskName"
    } else {
        Write-Result "Unregister: 未注册，无需注销"
    }
    exit 0
}

if (-not $Apply) {
    Write-Result 'DRY-RUN：未注册。确认无误后加 -Apply 注册。'
    exit 0
}

Register-ScheduledTask -TaskName $TaskName -InputObject $Task -Force | Out-Null
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Result ("Register: 已注册 {0}，下次运行 {1}" -f $TaskName, $info.NextRunTime)

# 立刻跑一次，验证采集器在计划任务身份下能写账
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 8
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Result ("Register: 立即执行一次 → last={0} result={1}" -f $info.LastRunTime, $info.LastTaskResult)
