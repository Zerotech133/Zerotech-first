# 一键重启 8097 推送中台 + feishu_bot_ws，让 2026-11-21 的降噪代码生效
# 生成于 2026-11-21 00:42；以**管理员身份**运行：
#   powershell -NoProfile -ExecutionPolicy Bypass -File "C:\项目\老田的AI助手\portal\restart_stack_20261121.ps1"

param(
    [switch]$DryRun
)

$ErrorActionPreference = "Continue"
$HB   = "C:\项目\老田的AI助手\portal\logs\feishu_bot_heartbeat.txt"
$BLOG = "C:\项目\老田的AI助手\portal\logs\feishu_bot.log"
$BOUT = "C:\项目\老田的AI助手\portal\logs\feishu_bot_out.log"

function Say($m) { Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $m) }

# ---------- 0) 权限检查（DryRun 跳过）----------
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$pr = New-Object Security.Principal.WindowsPrincipal($id)
$isAdmin = $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $DryRun -and -not $isAdmin) {
    Say "!! 需要管理员权限。请右键 PowerShell -> 以管理员身份运行，再执行本脚本。"
    Say "   当前用户: $($id.Name)  Elevated=False"
    exit 2
}
if ($isAdmin) { Say "权限 OK（管理员）" } else { Say "当前非管理员（DryRun 可继续）" }

# ---------- 1) 记录基线 ----------
$c8097 = Get-NetTCPConnection -LocalPort 8097 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
$pid8097 = $null
if ($c8097) { $pid8097 = $c8097.OwningProcess }
Say "8097 PID = $pid8097"

$hbAge = -1
if (Test-Path $HB) {
    $hbAge = [int]((Get-Date) - (Get-Item $HB).LastWriteTime).TotalSeconds
}
Say "心跳 age = ${hbAge}s"

# bot 判据：Session 0 里内存最大、且不是 8097 的 python
$cands = @(Get-CimInstance Win32_Process -Filter "SessionId=0 AND Name='python.exe'" -ErrorAction SilentlyContinue |
           Where-Object { $_.ProcessId -ne $pid8097 } |
           Sort-Object WorkingSetSize -Descending)
if ($cands.Count -eq 0) {
    Say "!! 找不到 Session 0 的 python 候选，中止"
    exit 3
}
$bot = $cands[0]
Say ("bot 候选 PID={0}  {1}MB  created={2}" -f $bot.ProcessId, [int]($bot.WorkingSetSize/1MB), $bot.CreationDate)

if ($DryRun) {
    Say "DryRun：不执行终止。候选如上。"
    exit 0
}

# ---------- 1.5) 先置旧心跳（基线）----------
# 顺序很重要：先置旧再杀。否则杀的过程中残留实例又写一次心跳，
# 看护下一次判活会看到"新鲜"，继续跳过 —— 2026-11-21 01:23 停摆 11 分钟即此因。
if (Test-Path $HB) {
    try {
        (Get-Item $HB).LastWriteTime = (Get-Date).AddHours(-1)
        Say "心跳已置为 1 小时前（基线）"
    } catch { Say "  置旧失败: $($_.Exception.Message)" }
}

# ---------- 2) 停 8097 ----------
if ($pid8097) {
    Say "停止 8097 (PID $pid8097) ..."
    try { Stop-Process -Id $pid8097 -Force -ErrorAction Stop; Say "  已终止" }
    catch { Say "  失败: $($_.Exception.Message)" }
    Start-Sleep -Seconds 2
}

# ---------- 3) 停 bot：杀 Session 0 除 8097 外的全部 python ----------
# 2026-11-21 教训：22:47:45 那次启动是**双实例**（两条 bot ws starting），
# 按「内存最大选一个」只杀掉其一，另一个继续写心跳 → 看护判活 → 不拉起。
# Session 0 里其余 1-4MB 的 python 都是 bot 的历史实例或卡死残留，一并清掉。
$victims = @(Get-CimInstance Win32_Process -Filter "SessionId=0 AND Name='python.exe'" -ErrorAction SilentlyContinue |
             Where-Object { $_.ProcessId -ne $pid8097 })
Say ("待终止 {0} 个 python（已排除 8097）" -f $victims.Count)
foreach ($v in $victims) {
    Say ("  kill PID={0}  {1}MB  created={2}" -f $v.ProcessId, [int]($v.WorkingSetSize/1MB), $v.CreationDate)
    try { Stop-Process -Id $v.ProcessId -Force -ErrorAction Stop }
    catch { Say ("    失败: " + $_.Exception.Message) }
}
Start-Sleep -Seconds 3

# ---------- 4) 立刻触发两个看护（不用等 5 分钟）----------
if (Test-Path $HB) {
    try {
        (Get-Item $HB).LastWriteTime = (Get-Date).AddHours(-1)
        Say "心跳再次置旧（确保看护必然判死）"
    } catch { Say "  置旧失败: $($_.Exception.Message)" }
}

Say "触发看护任务 ..."
foreach ($t in @("AI工作站推送中台守护8097", "DSHBotWatchdog")) {
    try {
        Start-ScheduledTask -TaskName $t -ErrorAction Stop
        Say "  $t 已触发"
    } catch {
        Say "  $t 触发失败: $($_.Exception.Message)（等它自己 5 分钟内跑）"
    }
}

# ---------- 5) 轮询验证（最多 5 分钟）----------
Say "等待拉起（最多 300s）..."
$deadline = (Get-Date).AddSeconds(300)
$ok8097 = $false
$okBot  = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 15
    if (-not $ok8097) {
        $x = Get-NetTCPConnection -LocalPort 8097 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($x) { $ok8097 = $true; Say "  8097 已恢复 PID=$($x.OwningProcess)" }
    }
    if (-not $okBot -and (Test-Path $HB)) {
        $a = [int]((Get-Date) - (Get-Item $HB).LastWriteTime).TotalSeconds
        if ($a -lt 120) { $okBot = $true; Say "  心跳已刷新 age=${a}s" }
    }
    if ($ok8097 -and $okBot) { break }
}

# ---------- 6) 终验 ----------
Say "=== 终验 ==="
Say ("8097  : " + $(if ($ok8097) { "OK" } else { "FAIL" }))
Say ("心跳  : " + $(if ($okBot) { "OK" } else { "FAIL" }))

if (Test-Path $BOUT) {
    $boot = Get-Content $BOUT -Tail 6 -Encoding UTF8
    Say "feishu_bot_out.log 尾部:"
    $boot | ForEach-Object { Say ("  " + $_) }
}
if (Test-Path $BLOG) {
    $cw = Select-String -Path $BLOG -Pattern 'code watch' -Encoding UTF8 | Select-Object -Last 3
    if ($cw) {
        Say "自换血线程（关键判据）:"
        $cw | ForEach-Object { Say ("  " + $_.Line) }
    } else {
        Say "自换血线程: 尚未出现 'code watch' 日志（新进程刚起时约 15s 内打印）"
    }
}

Say "=== 完成 ==="
if ($ok8097 -and $okBot) { exit 0 } else { exit 4 }
