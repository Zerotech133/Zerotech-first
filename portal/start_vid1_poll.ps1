# 张嶷（VID1）飞书轮询守护启动器（2026-11-22）
# 用途：计划任务宿主调用。幂等 —— 已在跑就零副作用退出。
# 掉线重拉：计划任务每 5 分钟触发一次，发现进程没了就重新拉起。

$ErrorActionPreference = 'Continue'
$log = 'C:\Temp\vid1_poll_task.log'

function Write-Log($msg) {
    ('{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg) |
        Out-File -FilePath $log -Append -Encoding utf8
}

# ── 1) 幂等：已有 vid1_poll 进程则退出 ──────────────────────
$existing = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -match 'vid1_poll\.py' }

if ($existing) {
    Write-Log ("skip: already running pid={0}" -f ($existing.ProcessId -join ','))
    exit 0
}

# ── 2) 取 DeepSeek key（从 zhaoyun 的 .env 复制，避免硬编码）──
$key = ''
try {
    $env_txt = Get-Content 'C:\Users\t\.hermes\profiles\zhaoyun\.env' -Raw -Encoding UTF8
    if ($env_txt -match '(?m)^DEEPSEEK_API_KEY=(\S+)') { $key = $Matches[1] }
} catch {
    Write-Log ('warn: 读 key 失败 {0}' -f $_.Exception.Message)
}

if (-not $key) {
    Write-Log 'abort: DEEPSEEK_API_KEY 未取到'
    exit 1
}

# ── 3) 启动（分离，不阻塞任务宿主）──────────────────────────
$env:DEEPSEEK_API_KEY = $key
try {
    $p = Start-Process -FilePath 'C:\Program Files\Python311\python.exe' `
        -ArgumentList @('-X','utf8','C:\aios\portal\vid1_poll.py') `
        -WorkingDirectory 'C:\aios\portal' `
        -WindowStyle Hidden -PassThru
    Write-Log ("started pid={0}" -f $p.Id)
    exit 0
} catch {
    Write-Log ('error: {0}' -f $_.Exception.Message)
    exit 1
}
