# run_alerts_shadow_boot.ps1 - alerts_shadow.py (8001) watchdog wrapper
# 2026-11-11 FIX: python path changed to ASCII-only Python311 (中文路径在 PS5 GBK 读脚本时乱码)

$py = 'C:\Program Files\Python311\pythonw.exe'
$script = 'C:\项目\老田的AI助手\tools\alerts_shadow.py'
$port = 8101
$log = 'C:\Temp\alerts_shadow_boot.log'

function Write-Log($msg) {
    $ts = Get-Date -Format 'MM-dd HH:mm:ss'
    "$ts $msg" | Out-File -Append -Encoding utf8 $log
}

function Test-Port([int]$p) {
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect('127.0.0.1', $p, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(800)) { return $false }
        $client.EndConnect($iar)
        return $true
    } catch { return $false }
    finally { if ($client) { try { $client.Close() } catch { } } }
}

function Test-Health([int]$p) {
    # 2026-11-25：真探活。原 Test-Port 只判断 TCP 能不能连上，
    # 而 8001 曾「进程活着 + 端口 Listen + HTTP 从 07:03 起就不可用」，
    # 只判 TCP 的探活一路报 OK，骗了 4 小时（典型假绿）。
    # 判据：GET /api/health 必须返回 200，否则视为不可用。
    try {
        $r = Invoke-WebRequest -Uri ("http://127.0.0.1:{0}/api/health" -f $p) `
            -TimeoutSec 4 -UseBasicParsing -ErrorAction Stop
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

Write-Log "=== run (port=$port) ==="

$tcp = Test-Port $port
$http = Test-Health $port
if ($http) {
    Write-Log "probe OK http 200 already serving (tcp=$tcp) - exit 0"
    exit 0
}
if ($tcp -and -not $http) {
    Write-Log "probe FAIL tcp=$tcp but http NOT 200 -- 端口开着但服务不可用（假绿形态），按 DOWN 处理"
} else {
    Write-Log "probe FAIL not listening (tcp=$tcp http=$http) - starting..."
}

if (-not (Test-Path $py)) { Write-Log "FAIL python not found: $py"; exit 1 }

try {
    $proc = Start-Process -FilePath $py -ArgumentList @('-X','utf8',$script,'--port',"$port") `
        -WindowStyle Hidden -PassThru -ErrorAction Stop
    Write-Log "STARTED pid=$($proc.Id)"
} catch {
    Write-Log "FAIL Start-Process: $($_.Exception.Message)"; exit 1
}

for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Milliseconds 1000
    if (Test-Health $port) { Write-Log "http ready after $($i+1)s - exit 0"; exit 0 }
}
Write-Log "http NOT ready after 15s (tcp=$(Test-Port $port)) - exit 1"
exit 1
