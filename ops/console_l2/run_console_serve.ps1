# run_console_serve.ps1 — 主公台（8099）只读服务启动器
# 2026-11-24 建立。L2 动作：由计划任务 ZhugeConsoleServe 调用（AtLogOn + 每 10 分钟兜底）。
#
# 设计：
#   - idempotent：先探 /api/health，已 serving 就 skip（避免 Repeated 触发时反复起进程）
#   - 只读服务：tools/console_server.py 仅绑 127.0.0.1:8099，只 serve portal/static/console/
#   - 失败留痕：日志写 C:\Temp\console_serve.log，不静默
#   - 不碰 8091/8734，不动任何现有服务

$ErrorActionPreference = 'SilentlyContinue'
$log = 'C:\Temp\console_serve.log'
$py = 'C:\Program Files\Python311\python.exe'
$script = 'C:\aios\tools\console_server.py'
$url = 'http://127.0.0.1:8099/api/health'

function Write-Log([string]$msg) {
    ('{0} {1}' -f (Get-Date -Format 's'), $msg) | Out-File -FilePath $log -Append -Encoding utf8
}

# 1) 探活：已在服务就跳过
try {
    $r = Invoke-WebRequest -Uri $url -TimeoutSec 3 -UseBasicParsing
    if ($r.StatusCode -eq 200) {
        Write-Log 'skip: 8099 already serving'
        exit 0
    }
} catch {
    # 未服务，继续启动
}

# 2) 前置检查
if (-not (Test-Path $script)) {
    Write-Log ('missing: ' + $script)
    exit 2
}
if (-not (Test-Path $py)) {
    Write-Log ('missing python: ' + $py)
    exit 2
}

# 3) 启动（隐藏窗口，独立进程）
Start-Process -FilePath $py `
    -ArgumentList '-X', 'utf8', $script, '--port', '8099' `
    -WorkingDirectory 'C:\aios' `
    -WindowStyle Hidden
Start-Sleep -Seconds 3

# 4) 启动后验证（不信"已提交作业"，只信 health）
try {
    $r = Invoke-WebRequest -Uri $url -TimeoutSec 5 -UseBasicParsing
    if ($r.StatusCode -eq 200) {
        Write-Log ('started OK health=' + $r.StatusCode)
        exit 0
    }
    Write-Log ('start returned ' + $r.StatusCode)
    exit 1
} catch {
    Write-Log ('start FAILED: ' + $_.Exception.Message)
    exit 1
}
