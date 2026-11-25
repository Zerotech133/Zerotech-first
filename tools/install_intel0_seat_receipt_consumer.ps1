# INTEL0 - install Intel0SeatReceiptConsume scheduled task (inbox consumer)
#
# MUST RUN AS ADMINISTRATOR. Register-ScheduledTask requires elevated token.
# Usage (in an elevated PowerShell):
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_seat_receipt_consumer.ps1 -Install
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_seat_receipt_consumer.ps1 -Enable
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_seat_receipt_consumer.ps1 -Verify
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\aios\tools\install_intel0_seat_receipt_consumer.ps1 -Uninstall
#
# Approved 2026-11-26 by A0 (five elements):
#   frequency = every 15 minutes
#   scope     = full run (routine consume + needs_* draft), no --limit / --ids
#   alert     = stdout + existing ledger.json only (no external channel)
#   rollback  = register DISABLED, verify, then enable
#
# What the action does (side-effect boundary, audited 2026-11-26):
#   - routine    : real consume (inbox -> processed), ledger done
#   - needs_*    : draft only into pending_seat/, state stays inbox (NO auto-ACK)
#   - waiting_seat is terminal: repeated run is a no-op (idempotency fix 2026-11-26)
#   - never deletes data; only gateway's inbox->processed move
#   - no network, no model calls, no service touch
#   - all paths ASCII (PS 5.1 is unreliable with non-ASCII paths)

param(
    [switch]$Install,
    [switch]$Enable,
    [switch]$Verify,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$Name    = 'Intel0SeatReceiptConsume'
$Py      = 'C:\Program Files\Python311\python.exe'
$Script  = 'C:\aios\agent_platform\bridge_inbox\seat_receipt.py'
$Root    = 'C:\aios\agent_platform\bridge_inbox'
$WorkDir = 'C:\aios'
$Desc    = 'INTEL0 seat_receipt inbox consumer (run --apply every 15 min, full scope)'

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Show-State {
    $t = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $t) { Write-Output "STATE absent"; return }
    $i = Get-ScheduledTaskInfo -TaskName $Name
    Write-Output ("STATE " + $t.State)
    Write-Output ("EXECUTE " + $t.Actions[0].Execute)
    Write-Output ("ARGUMENTS " + $t.Actions[0].Arguments)
    Write-Output ("WORKDIR " + $t.Actions[0].WorkingDirectory)
    Write-Output ("TRIGGER_ENABLED " + $t.Triggers[0].Enabled)
    Write-Output ("REPEAT_INTERVAL " + $t.Triggers[0].Repetition.Interval)
    Write-Output ("REPEAT_DURATION " + $t.Triggers[0].Repetition.Duration)
    Write-Output ("LOGON " + $t.Principal.LogonType + " RUNLEVEL " + $t.Principal.RunLevel + " USER " + $t.Principal.UserId)
    Write-Output ("DESCRIPTION " + $t.Description)
    Write-Output ("NEXTRUN " + $i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss'))
    Write-Output ("LASTRUN " + $i.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss'))
    Write-Output ("LASTRESULT " + $i.LastTaskResult)
}

if (-not (Test-Admin)) {
    Write-Output "ERROR: NOT ADMINISTRATOR. Run this in an elevated PowerShell."
    exit 2
}

if ($Install) {
    if (-not (Test-Path -LiteralPath $Py)) { Write-Output "ERROR: python not found: $Py"; exit 3 }
    if (-not (Test-Path -LiteralPath $Script)) { Write-Output "ERROR: script not found: $Script"; exit 3 }
    if (-not (Test-Path -LiteralPath $Root)) { Write-Output "ERROR: root not found: $Root"; exit 3 }
    $existing = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
        Write-Output "REMOVED_EXISTING $Name"
    }
    $arg = '"' + $Script + '" --run --apply --root "' + $Root + '"'
    $action = New-ScheduledTaskAction -Execute $Py -Argument $arg -WorkingDirectory $WorkDir
    $start = (Get-Date).Date
    $trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Days 3650)
    $trigger.Enabled = $true
    $principal = New-ScheduledTaskPrincipal -UserId 't' -LogonType S4U -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -StartWhenAvailable -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description $Desc | Out-Null
    Disable-ScheduledTask -TaskName $Name | Out-Null
    Write-Output "INSTALLED_DISABLED $Name"
    Show-State
    exit 0
}

if ($Enable) {
    $t = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $t) { Write-Output "ERROR: task absent; run -Install first"; exit 4 }
    Enable-ScheduledTask -TaskName $Name | Out-Null
    Write-Output "ENABLED $Name"
    Show-State
    exit 0
}

if ($Uninstall) {
    $t = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $t) { Write-Output "ABSENT $Name (nothing to remove)"; exit 0 }
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    Write-Output "UNINSTALLED $Name"
    exit 0
}

if ($Verify) { Show-State; exit 0 }

Write-Output "Specify one of: -Install / -Enable / -Verify / -Uninstall"
exit 1
