# A1 rollback - PaperTrade open trigger 09:36:30 -> 09:35:00
# Approved batch: 2026-11-18 08:35 (T1 window reopened).
# Pure ASCII on purpose: PS 5.1 reads UTF-8 no-BOM scripts as GBK and can swallow newlines.
# Preferred path: symmetric rollback via Set-ScheduledTask. No task re-registration.
# Verify after running: triggers = 09:35:00 / 18:25:00, State = Ready.
$ErrorActionPreference = 'Stop'
$taskName = 'PaperTrade'
$expectedCurrent = '2026-11-14T09:36:30+08:00'
$restoreTo = '2026-11-14T09:35:00+08:00'
$secondTrigger = '2026-11-14T18:25:00+08:00'

$t = Get-ScheduledTask -TaskName $taskName
if ($t.Triggers.Count -ne 2) { throw 'ROLLBACK_ABORT trigger_count_mismatch' }
if ($t.Triggers[0].StartBoundary -ne $expectedCurrent) { throw 'ROLLBACK_ABORT first_trigger_unexpected' }
if ($t.Triggers[1].StartBoundary -ne $secondTrigger) { throw 'ROLLBACK_ABORT second_trigger_unexpected' }

$triggers = $t.Triggers
$triggers[0].StartBoundary = $restoreTo
Set-ScheduledTask -TaskName $taskName -Trigger $triggers | Out-Null

$c = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
Write-Output ("ROLLBACK_TRIGGERS=" + (($c.Triggers | ForEach-Object { $_.StartBoundary }) -join ' || '))
Write-Output ("ROLLBACK_STATE=" + $c.State)
Write-Output ("ROLLBACK_NEXTRUN=" + $info.NextRunTime)
