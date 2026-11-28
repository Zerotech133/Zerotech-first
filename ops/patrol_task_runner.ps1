# Four-machine patrol task runner (CMP-39). Wrapper used by scheduled tasks.
# Machine receipts: ops\patrol_receipts\<machine>.jsonl (append-only).
# All probes are read-only. Production interpreter: C:\Program Files\Python311\python.exe
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('remote02', 'remote04', 'm5', 'zeroq', 'aggregate')]
    [string]$Machine
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$repo = Split-Path -Parent $PSScriptRoot
$py = 'C:\Program Files\Python311\python.exe'
$script = Join-Path $PSScriptRoot 'four_machine_patrol.py'
$log = Join-Path $env:TEMP ('patrol_' + $Machine + '.log')

if (-not (Test-Path -LiteralPath $py)) {
    '[' + (Get-Date -Format s) + '] python not found: ' + $py |
        Out-File -FilePath $log -Append -Encoding utf8
    exit 3
}

$('[' + (Get-Date -Format s) + '] START ' + $Machine) |
    Out-File -FilePath $log -Append -Encoding utf8

& $py -X utf8 $script --machine $Machine 2>&1 |
    Out-File -FilePath $log -Append -Encoding utf8

$('[' + (Get-Date -Format s) + '] END rc=' + $LASTEXITCODE) |
    Out-File -FilePath $log -Append -Encoding utf8

exit $LASTEXITCODE
