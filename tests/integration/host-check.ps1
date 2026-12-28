#requires -Version 7.2
# Read only. Check after a normal host restart and again before commissioning another lab.
[CmdletBinding(DefaultParameterSetName='AfterRestart')]
param(
    [Parameter(Mandatory,ParameterSetName='AfterRestart')][datetimeoffset]$PreviousBootUtc,
    [Parameter(Mandatory,ParameterSetName='Baseline')][switch]$Baseline,
    [Parameter(Mandatory)][string]$Directory,
    [ValidateRange(1024,65536)][int]$GuestMiB = 6144,
    [ValidateRange(0,1048576)][int]$GrowthMiB = 62464,
    [ValidateRange(0,65536)][int]$WorkMiB = 0
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'lab-host.ps1')

$root = Resolve-LocalAILabDirectory $Directory
$os = Get-CimInstance Win32_OperatingSystem
$boot = $os.LastBootUpTime.ToUniversalTime()
if (!$Baseline -and $boot -le $PreviousBootUtc.UtcDateTime.AddMinutes(1)) { throw 'Windows has not restarted since the recorded host check.' }
$version = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$computer = Get-CimInstance Win32_ComputerSystem
$guard = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard
if ($version.EditionID -notin @('Professional','Enterprise') -or [int]$version.CurrentBuild -lt 22631 -or
    !$computer.HypervisorPresent -or !$os.DataExecutionPrevention_Available -or
    $guard.VirtualizationBasedSecurityStatus -ne 2 -or $guard.AvailableSecurityProperties -notcontains 1) {
    throw 'Recheck this Windows host and the previously active virtualization security settings.'
}
$features = Get-CimInstance Win32_OptionalFeature -Filter "Name LIKE 'Microsoft-Hyper-V%' OR Name='VirtualMachinePlatform' OR Name='Microsoft-Windows-Subsystem-Linux'"
$enabled = @($features | Where-Object InstallState -eq 1 | Select-Object -ExpandProperty Name)
$required = @('Microsoft-Hyper-V-Hypervisor','Microsoft-Hyper-V-Services',
    'Microsoft-Hyper-V-Management-PowerShell','Microsoft-Hyper-V-Management-Clients',
    'VirtualMachinePlatform','Microsoft-Windows-Subsystem-Linux')
$missing = @($required | Where-Object { $enabled -notcontains $_ })
$state = 'Baseline only'
if (!$Baseline) {
    if ($missing.Count) { throw "Windows feature unavailable or pending: $($missing[0])" }
    if ((Test-Path -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
        (Get-Service vmms).Status -ne 'Running' -or !(Get-Command Get-VM -ErrorAction SilentlyContinue) -or
        !(Get-VMHost -ErrorAction Stop)) { throw 'Hyper-V is pending or not available to this operator.' }
    $state = 'Ready'
}
$wsl = ((& wsl.exe --version | Out-String) -replace '\x00','')
if ($LASTEXITCODE -or $wsl -notmatch '(?i)\bWSL[^0-9\r\n]*(\d+\.\d+\.\d+(?:\.\d+)?)' -or
    [version]$Matches[1] -lt [version]'2.1.5') { throw 'Check the WSL installation.' }
$wslVersion = $Matches[1]
$info = & docker.exe --context desktop-linux info --format '{{.OSType}}|{{.Architecture}}|{{.KernelVersion}}|{{.ServerVersion}}|{{.ContainersRunning}}'
if ($LASTEXITCODE -or !$info) { throw 'Docker Desktop is unavailable.' }
$desktop = $info -split '\|'
if ($desktop.Count -ne 5 -or $desktop[0] -ne 'linux' -or $desktop[1] -ne 'x86_64' -or
    $desktop[2] -notmatch 'microsoft-standard-WSL2') { throw 'Check the Docker Desktop WSL 2 Linux engine.' }
$compose = & docker.exe --context desktop-linux compose version --short
if ($LASTEXITCODE -or !$compose) { throw 'Docker Compose is unavailable.' }
$gpu = @(& nvidia-smi.exe --query-gpu=name,driver_version,memory.total,memory.free --format=csv,noheader,nounits)
if ($LASTEXITCODE -or $gpu.Count -ne 1 -or $gpu[0] -notmatch '^NVIDIA GeForce RTX 3070 Ti,\s*[\d.]+,\s*8192,\s*\d+$') {
    throw 'Check the expected Windows GPU and driver.'
}
$budget = Get-LocalAILabCapacity $root
Confirm-LocalAILabCapacity $budget $GuestMiB $GrowthMiB $WorkMiB
[pscustomobject]@{
    BootUtc=$boot.ToString('o'); HyperV=$state; MissingFeatures=$missing -join ', '; WSL=$wslVersion; Docker=$desktop[3]; Compose=$compose
    GPU=$gpu[0]; ContainersRunning=$desktop[4]; GuestMiB=$GuestMiB; WorkMiB=$WorkMiB
    GrowthMiB=$GrowthMiB; FreeRAMMiB=$budget.FreeRAMMiB; FreeCommitMiB=$budget.FreeCommitMiB
    DiskFreeMiB=$budget.DiskFreeMiB
}
