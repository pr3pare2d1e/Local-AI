#requires -Version 7.2
# Read only. Never start a VM, apply a route or manage a worker here.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Lab,
    [ValidateSet('before-boot','running','browser','private-network')][string]$Phase = 'before-boot',
    [ValidateSet('deploy','dev','restore')][string]$Mode = 'deploy',
    [string]$Profile
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'lab-host.ps1')
$Lab = Resolve-LocalAILabDirectory $Lab
$boot = $Phase -eq 'before-boot'
$record = if ($boot) { Read-LocalAILab $Lab } else { Read-LocalAILab $Lab $Mode }
$state = if ($boot) { 'Off' } else { 'Running' }
$vm = Confirm-LocalAILabVM $Lab $record $state
$memory = [math]::Ceiling($vm.MemoryStartup / 1MB)
if ($memory -lt 1) { throw 'Missing VM startup memory.' }
$budget = Get-LocalAILabCapacity $Lab
if ($boot) {
    Confirm-LocalAILabCapacity $budget $memory
} else {
    Confirm-LocalAILabCapacity $budget
    Confirm-LocalAILabGuest $Lab $record
    if ($Phase -eq 'browser') {
        if (!$record.ai.StartsWith('https://') -or !$record.platform.StartsWith('https://')) {
            throw 'A Windows browser needs the approved pair of private HTTPS sites.'
        }
        $record | ConvertTo-Json -Depth 4 -Compress
        return
    }
    if ($Phase -eq 'private-network') { Confirm-LocalAIWorkerBindings $Profile }
}
[pscustomobject]@{ VM=$vm.Name; VMSizeMiB=$memory; FreeCommitMiB=$budget.FreeCommitMiB
    FreeRAMMiB=$budget.FreeRAMMiB; DiskFreeMiB=$budget.DiskFreeMiB; Phase=$Phase }
Write-Output 'Minimum reserve checked. Budget builds, transfers and Docker separately before proceeding.'
