# DataLineageServe 看护 (2026-11-25)
#
# 为什么需要：DataLineageServe 任务是 Daily 00:05 启动，进程挂了当天不会自动恢复。
# 本脚本每 5 分钟跑一次：端口 8112 不通就把它拉起来。
#
# 为什么不用计划的 AtLogOn 触发器 + RestartCount：
#   实测 Register-ScheduledTask 加 -AtLogOn / -RestartCount / ExecutionTimeLimit=Zero
#   会报 Access is denied (0x80070005)，而最小参数集（Daily + StartWhenAvailable）
#   能注册成功。所以拆成「每日拉一次 + 每 5 分钟看护」两个任务。
#
# 退出码：0 = 端口通（无需动作）或已成功拉起；1 = 拉起失败。

$ErrorActionPreference = 'Continue'

$py = 'C:\Program Files\Python311\python.exe'
$script = 'C:\项目\老田的AI助手\ops\serve_data_lineage.py'
$log = 'C:\Temp\data_lineage_guard.log'
$port = 8112

$probe = New-Object System.Net.Sockets.TcpClient
$up = $false
try {
    $probe.Connect('127.0.0.1', $port)
    $up = $probe.Connected
} catch { $up = $false } finally { $probe.Close() }

if ($up) {
    exit 0
}

Add-Content -Path $log -Value ('down, restarting ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')) -Encoding ascii
try {
    Start-Process -FilePath $py -ArgumentList @('-X','utf8',$script,'--port',"$port") `
        -WorkingDirectory 'C:\项目\老田的AI助手' -WindowStyle Hidden `
        -RedirectStandardOutput 'C:\Temp\data_lineage_serve.out' `
        -RedirectStandardError  'C:\Temp\data_lineage_serve.err' | Out-Null
    Start-Sleep -Seconds 2
    $probe2 = New-Object System.Net.Sockets.TcpClient
    try {
        $probe2.Connect('127.0.0.1', $port)
        $ok2 = $probe2.Connected
    } catch { $ok2 = $false } finally { $probe2.Close() }
    Add-Content -Path $log -Value ('restart result=' + $ok2 + ' ' + (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')) -Encoding ascii
    if ($ok2) { exit 0 } else { exit 1 }
} catch {
    Add-Content -Path $log -Value ('restart error ' + $_.Exception.Message) -Encoding ascii
    exit 1
}
