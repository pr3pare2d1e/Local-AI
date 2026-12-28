#requires -Version 7.2
# Capture only bounded metrics, a target digest and reachability. Never collect process arguments or logs.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Directory,
    [Parameter(Mandatory)][string]$Lab,
    [ValidateSet('deploy','dev','restore')][string]$Mode = 'deploy',
    [ValidateRange(1,14400)][int]$Samples = 180,
    [ValidateRange(3,60)][int]$Interval = 5
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'lab-host.ps1')
$Directory = Resolve-LocalAILabDirectory $Directory
$Lab = Resolve-LocalAILabDirectory $Lab
$record = Read-LocalAILab $Lab $Mode
$null = Confirm-LocalAILabVM $Lab $record Running
Confirm-LocalAILabGuest $Lab $record
if (!$record.platform.StartsWith('https://')) { throw 'Windows monitoring requires the approved HTTPS lab site.' }
$log = Join-Path $Directory ('resources-' + [guid]::NewGuid().ToString('N') + '.csv')
$failures = 0
Write-Output $log
for ($i=0; $i -lt $Samples; $i++) {
    $vm = Confirm-LocalAILabVM $Lab $record Running
    $budget = Get-LocalAILabCapacity $Lab
    if ((Read-LocalAILab $Lab $Mode).digest -cne $record.digest) { throw 'Lab changed during monitoring.' }
    $fields = @($null, $null, $null, $null)
    if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
        $gpu = @(& nvidia-smi.exe --query-gpu=memory.used,memory.free,utilization.gpu,temperature.gpu --format=csv,noheader,nounits)
        if (!$LASTEXITCODE -and $gpu.Count -eq 1) {
            $values = $gpu[0] -split ',\s*'
            if ($values.Count -eq 4) {
                for ($j=0; $j -lt 4; $j++) {
                    if ($values[$j] -match '^\d{1,8}$') { $fields[$j] = [int]$values[$j] }
                }
            }
        }
    }
    $reach = 'unavailable'
    try {
        $response = Invoke-WebRequest -Uri $record.platform -NoProxy -TimeoutSec 5 -MaximumRedirection 0
        if ($response.StatusCode -eq 200) { $reach = 'ok' }
    } catch { $reach = 'unavailable' }
    if ($reach -eq 'ok') { $failures = 0 } else { $failures++ }
    [pscustomobject]@{
        utc=[datetime]::UtcNow.ToString('o'); target=$record.digest; heartbeat=[string]$vm.Heartbeat
        commitFreeMiB=$budget.FreeCommitMiB; availableMiB=$budget.FreeRAMMiB; diskFreeMiB=$budget.DiskFreeMiB
        usedVRAM=$fields[0]; freeVRAM=$fields[1]; loadPercent=$fields[2]; temperatureC=$fields[3]; lab=$reach
    } | Export-Csv -LiteralPath $log -Append -NoTypeInformation
    Confirm-LocalAILabCapacity $budget
    if ($failures -ge 2) { throw 'Pause the trial. Two consecutive lab checks failed.' }
    if ($i+1 -lt $Samples) { Start-Sleep -Seconds $Interval }
}
Confirm-LocalAILabGuest $Lab $record
