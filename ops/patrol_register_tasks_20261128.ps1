# Patrol task registration (CMP-39). Registers 5 daily tasks: 08:05/08:10/08:15/08:20/08:25.
# Re-run to re-register (idempotent per task name). Runner: patrol_task_runner.ps1 (UTF-8 BOM).
# Seat: 田丰 2026-11-28

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $PSScriptRoot 'patrol_task_runner.ps1'

if (-not (Test-Path -LiteralPath $runner)) { throw "runner missing: $runner" }

$defs = @(
    @{ Name = 'Patrol-Remote02';  Time = '08:05'; Machine = 'remote02' },
    @{ Name = 'Patrol-Remote04';  Time = '08:10'; Machine = 'remote04' },
    @{ Name = 'Patrol-M5';        Time = '08:15'; Machine = 'm5' },
    @{ Name = 'Patrol-Zeroq';     Time = '08:20'; Machine = 'zeroq' },
    @{ Name = 'Patrol-Aggregate'; Time = '08:25'; Machine = 'aggregate' }
)

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

foreach ($d in $defs) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Machine {1}" -f $runner, $d.Machine) `
        -WorkingDirectory $repo
    $trigger = New-ScheduledTaskTrigger -Daily -At $d.Time
    $existing = Get-ScheduledTask -TaskName $d.Name -ErrorAction SilentlyContinue
    if ($existing) { Unregister-ScheduledTask -TaskName $d.Name -Confirm:$false }
    Register-ScheduledTask -TaskName $d.Name -Action $action -Trigger $trigger `
        -Settings $settings -Description "Four-machine daily patrol (CMP-39). Receipts: ops\patrol_receipts\$($d.Machine).jsonl" | Out-Null
    Write-Host ("registered: {0} at {1} -> {2}" -f $d.Name, $d.Time, $d.Machine)
}

Write-Host '--- verify ---'
foreach ($d in $defs) {
    $t = Get-ScheduledTask -TaskName $d.Name -ErrorAction SilentlyContinue
    if ($t) {
        $info = $t | Get-ScheduledTaskInfo
        Write-Host ("{0}: state={1} next={2}" -f $d.Name, $t.State, $info.NextRunTime)
    } else {
        Write-Host ("{0}: MISSING" -f $d.Name)
    }
}
