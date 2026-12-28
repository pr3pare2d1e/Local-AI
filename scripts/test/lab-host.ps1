#requires -Version 7.2
# No Hyper-V calls or private files. Run in a separate scope from the sampler.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../tests/integration/lab-host.ps1')

$machine = @{lab_id='a'*32; vm_id=[guid]::NewGuid(); disk_id=[guid]::NewGuid(); switch_id=[guid]::NewGuid()}
$name = 'LocalAI-Lab-aaaaaaaaaaaa'
$fixture = @{
    Lab=$env:TEMP; Record=@{machine=$machine}; ExpectedState='Running'
    VM=@{Name=$name; Id=$machine.vm_id; Generation=2; State='Running'; Heartbeat='OkApplicationsUnknown'}
    Drives=@(@{Path=(Join-Path $env:TEMP ($name+'.vhdx'))})
    Disk=@{DiskIdentifier=$machine.disk_id; ParentPath=$null}
    Adapters=@(@{SwitchId=$machine.switch_id})
    Switch=@{Id=$machine.switch_id; SwitchType='Internal'}
    Firmware=@{SecureBoot='On'; SecureBootTemplate='MicrosoftUEFICertificateAuthority'}
}
Test-LocalAILabConfiguration @fixture
$bad = @(
    @{VM=@{Name='LocalAI-Phase1'}}, @{VM=@{Id=[guid]::NewGuid()}}, @{VM=@{Generation=1}},
    @{VM=@{State='Off'}}, @{VM=@{Heartbeat='NoContact'}}, @{Drives=@(@{Path='owner.vhdx'})},
    @{Disk=@{DiskIdentifier=[guid]::NewGuid()}}, @{Disk=@{ParentPath='owner.vhdx'}},
    @{Adapters=@(@{SwitchId=[guid]::NewGuid()})}, @{Adapters=$fixture.Adapters*2},
    @{Switch=@{SwitchType='External'}}, @{Firmware=@{SecureBoot='Off'}},
    @{Firmware=@{SecureBootTemplate='MicrosoftWindows'}}
)
foreach ($row in $bad) {
    $changed = $fixture.Clone()
    foreach ($key in $row.Keys) {
        if ($row[$key] -is [hashtable]) {
            $changed[$key] = $fixture[$key].Clone()
            foreach ($field in $row[$key].Keys) { $changed[$key][$field] = $row[$key][$field] }
        } else { $changed[$key] = $row[$key] }
    }
    $denied = $false
    try { Test-LocalAILabConfiguration @changed } catch {
        if ($_.Exception.Message -notmatch '^(Check the lab|Expected the identified|Lab heartbeat)') { throw }
        $denied = $true
    }
    if (!$denied) { throw 'Foreign or unhealthy lab incorrectly accepted.' }
}
$fixture.VM.State = 'Off'
$fixture.ExpectedState = 'Off'
Test-LocalAILabConfiguration @fixture
$budget = @{FreeCommitMiB=13312; FreeRAMMiB=13312; DiskFreeMiB=12288}
Confirm-LocalAILabCapacity $budget 8192
$scheduled = @{FreeCommitMiB=15360; FreeRAMMiB=15360; DiskFreeMiB=22528}
Confirm-LocalAILabCapacity $scheduled 8192 10240 2048
Confirm-LocalAILabCapacity @{FreeCommitMiB=4096; FreeRAMMiB=4096; DiskFreeMiB=12288}
$cases = @(
    @{Capacity=$budget; BootMiB=8192; GrowthMiB=1},
    @{Capacity=$budget; BootMiB=8192; WorkMiB=1},
    @{Capacity=$budget; WorkMiB=-1},
    @{Capacity=$budget; GrowthMiB=-1},
    @{Capacity=$budget; BootMiB=-1}
)
foreach ($key in $budget.Keys) {
    $low = $budget.Clone()
    $low[$key]--
    $cases += @{Capacity=$low; BootMiB=8192}
}
foreach ($case in $cases) {
    $denied = $false
    try { Confirm-LocalAILabCapacity @case } catch {
        if ($_.Exception.Message -notlike 'Insufficient lab*') { throw }
        $denied = $true
    }
    if (!$denied) { throw 'Invalid capacity budget accepted.' }
}
Write-Output "Verified two simulated VM states, $($bad.Count) invalid targets and $($cases.Count) capacity refusals."
