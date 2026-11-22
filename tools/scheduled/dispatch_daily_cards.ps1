# dispatch_daily_cards.ps1 — 每个工作日 09:10 推送「未决派单」卡片（t64）
# 验证期只推 A0 一个席位（--seats A0）；A0 确认格式后改成 --seats "" 走第一批（ARCH1+A0）
$ErrorActionPreference = 'Continue'
$py     = 'C:\Program Files\Python311\python.exe'
$script = 'C:\项目\老田的AI助手\tools\dispatch_daily_cards.py'
$logDir = 'C:\项目\老田的AI助手\work\dispatch_cards_logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
$log = Join-Path $logDir ("sched_" + (Get-Date -Format 'yyyyMMdd') + ".log")

$stdout = Join-Path $env:TEMP 'dispatch_cards_stdout.txt'
$stderr = Join-Path $env:TEMP 'dispatch_cards_stderr.txt'

$args = @('-X', 'utf8', $script, '--send', '--seats', 'A0')
$p = Start-Process -FilePath $py -ArgumentList $args -WorkingDirectory 'C:\项目\老田的AI助手' `
     -RedirectStandardOutput $stdout -RedirectStandardError $stderr -NoNewWindow -PassThru -Wait
$rc = $p.ExitCode

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $log -Encoding UTF8 -Value ("=== $stamp rc=$rc ===")
if (Test-Path $stdout) { Add-Content -Path $log -Encoding UTF8 -Value (Get-Content $stdout -Raw -Encoding UTF8) }
if (Test-Path $stderr) { Add-Content -Path $log -Encoding UTF8 -Value (Get-Content $stderr -Raw -Encoding UTF8) }

# 失败兜底：再往事件日志记一条（不静默）
if ($rc -ne 0) {
    Write-EventLog -LogName Application -Source 'Application' -EventId 6401 -EntryType Warning `
      -Message "dispatch_daily_cards 失败 rc=$rc，详见 $log" -ErrorAction SilentlyContinue
}
exit $rc
