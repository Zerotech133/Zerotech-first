# INTEL0 - one-shot installer for both approved scheduled tasks
#
# MUST RUN AS ADMINISTRATOR. Register-ScheduledTask requires elevated token.
# Usage (in an elevated PowerShell):
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_tasks_all.ps1 -InstallAll
#   -> registers BOTH tasks as DISABLED; prints full state for human verification
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_tasks_all.ps1 -EnableAll
#   -> enables BOTH after the operator has verified -InstallAll output
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_tasks_all.ps1 -VerifyAll
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_tasks_all.ps1 -UninstallAll
#
# Approved 2026-11-26 by A0 (five elements, per task):
#   Intel0SeatReceiptConsume : every 15 min / full scope / stdout+ledger /
#                              register DISABLED then enable after verify
#   Intel0S1GuardWatch       : hourly on the hour / state file+stdout /
#                              register DISABLED then enable after verify
#
# Rollback gate is preserved: -InstallAll NEVER enables. Human verifies,
# then -EnableAll. No UAC bypass, no Start-Process -Verb RunAs (broken here:
# both HTTPS_PROXY and https_proxy exist -> duplicate-key crash).
# All paths ASCII (PS 5.1 is unreliable with non-ASCII paths).

param(
    [switch]$InstallAll,
    [switch]$EnableAll,
    [switch]$VerifyAll,
    [switch]$UninstallAll
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$Py = 'C:\Program Files\Python311\python.exe'
$WorkDir = 'C:\aios'

$Tasks = @(
    @{
        Name    = 'Intel0SeatReceiptConsume'
        Script  = 'C:\aios\agent_platform\bridge_inbox\seat_receipt.py'
        Arg     = '"C:\aios\agent_platform\bridge_inbox\seat_receipt.py" --run --apply --root "C:\aios\agent_platform\bridge_inbox"'
        Desc    = 'INTEL0 seat_receipt inbox consumer (run --apply every 15 min, full scope)'
        Minutes = 15
    },
    @{
        Name    = 'Intel0S1GuardWatch'
        Script  = 'C:\aios\tools\intel0_s1_guard_watch.py'
        Arg     = '"C:\aios\tools\intel0_s1_guard_watch.py" --once'
        Desc    = 'INTEL0 S1 guard real-sample watcher (read-only, no ai.log write)'
        Minutes = 60
    }
)

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Show-One([string]$name) {
    $t = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $t) { Write-Output ("{0}: ABSENT" -f $name); return }
    $i = Get-ScheduledTaskInfo -TaskName $name
    Write-Output ("{0}: STATE={1} EXEC={2}" -f $name, $t.State, $t.Actions[0].Execute)
    Write-Output ("  ARGS={0}" -f $t.Actions[0].Arguments)
    Write-Output ("  WORKDIR={0} INTERVAL={1} LOGON={2}/{3} USER={4}" -f `
        $t.Actions[0].WorkingDirectory, $t.Triggers[0].Repetition.Interval, `
        $t.Principal.LogonType, $t.Principal.RunLevel, $t.Principal.UserId)
    Write-Output ("  NEXT={0} LAST={1} RESULT={2}" -f `
        $i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss'), `
        $i.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss'), $i.LastTaskResult)
}

function Require-Admin {
    if (-not (Test-Admin)) {
        Write-Output "ERROR: NOT ADMINISTRATOR. Run this in an elevated PowerShell."
        exit 2
    }
}

if ($InstallAll) {
    Require-Admin
    if (-not (Test-Path -LiteralPath $Py)) { Write-Output "ERROR: python not found: $Py"; exit 3 }
    foreach ($task in $Tasks) {
        if (-not (Test-Path -LiteralPath $task.Script)) {
            Write-Output ("ERROR: script not found: " + $task.Script); exit 3
        }
    }
    foreach ($task in $Tasks) {
        $name = $task.Name
        $existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if ($existing) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Output ("REMOVED_EXISTING " + $name)
        }
        $action = New-ScheduledTaskAction -Execute $Py -Argument $task.Arg -WorkingDirectory $WorkDir
        $start = (Get-Date).Date
        $trigger = New-ScheduledTaskTrigger -Once -At $start `
            -RepetitionInterval (New-TimeSpan -Minutes $task.Minutes) `
            -RepetitionDuration (New-TimeSpan -Days 3650)
        $trigger.Enabled = $true
        $principal = New-ScheduledTaskPrincipal -UserId 't' -LogonType S4U -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
            -StartWhenAvailable -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
            -Principal $principal -Settings $settings -Description $task.Desc | Out-Null
        Disable-ScheduledTask -TaskName $name | Out-Null
        Write-Output ("INSTALLED_DISABLED " + $name)
    }
    Write-Output "=== VERIFY (both DISABLED, do NOT enable until checked) ==="
    foreach ($task in $Tasks) { Show-One $task.Name }
    exit 0
}

if ($EnableAll) {
    Require-Admin
    foreach ($task in $Tasks) {
        $t = Get-ScheduledTask -TaskName $task.Name -ErrorAction SilentlyContinue
        if (-not $t) { Write-Output ("ERROR: " + $task.Name + " absent; run -InstallAll first"); exit 4 }
    }
    foreach ($task in $Tasks) {
        Enable-ScheduledTask -TaskName $task.Name | Out-Null
        Write-Output ("ENABLED " + $task.Name)
    }
    Write-Output "=== VERIFY (both ENABLED) ==="
    foreach ($task in $Tasks) { Show-One $task.Name }
    exit 0
}

if ($UninstallAll) {
    Require-Admin
    foreach ($task in $Tasks) {
        $t = Get-ScheduledTask -TaskName $task.Name -ErrorAction SilentlyContinue
        if ($t) {
            Unregister-ScheduledTask -TaskName $task.Name -Confirm:$false
            Write-Output ("UNINSTALLED " + $task.Name)
        } else {
            Write-Output ("ABSENT " + $task.Name + " (nothing to remove)")
        }
    }
    exit 0
}

if ($VerifyAll) {
    foreach ($task in $Tasks) { Show-One $task.Name }
    exit 0
}

Write-Output "Specify one of: -InstallAll / -EnableAll / -VerifyAll / -UninstallAll"
exit 1
