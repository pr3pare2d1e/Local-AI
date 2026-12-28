#requires -Version 7.2
# Only the Windows operator reads this directory. No keys or private records enter the package.
function Resolve-LocalAILabDirectory {
    param([Parameter(Mandatory)][string]$Directory)
    $repo = Split-Path (Split-Path $PSScriptRoot)
    if (!$IsWindows -or ![IO.Path]::IsPathFullyQualified($Directory)) {
        throw 'Use a private absolute Windows lab directory.'
    }
    $item = Get-Item -LiteralPath $Directory -Force
    if (!$item.PSIsContainer -or $item.FullName.StartsWith($repo, 'OrdinalIgnoreCase') -or
        $item.FullName -notmatch '^[A-Za-z]:\\' -or $item.FullName -match '(?i)[\\/]OneDrive[^\\/]*(?:[\\/]|$)') {
        throw 'Keep lab and evidence directories on an unsynced local drive outside the repository.'
    }
    for ($parent=$item; $null -ne $parent; $parent=$parent.Parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Refusing linked lab path.' }
    }
    return $item.FullName
}

function Read-LocalAILab {
    param([string]$Lab, [string]$Mode)
    $arguments = @('-IB', (Join-Path $PSScriptRoot 'lab.py'), 'host', $Lab)
    if ($Mode) { $arguments += $Mode }
    $raw = & python.exe @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Invalid private lab record.' }
    return ($raw | ConvertFrom-Json)
}

function Test-LocalAILabConfiguration {
    param([string]$Lab, $Record, [string]$ExpectedState, $VM, $Drives, $Disk, $Adapters, $Switch, $Firmware)
    $machine = $Record.machine
    $name = 'LocalAI-Lab-' + $machine.lab_id.Substring(0,12)
    if (!$VM -or [guid]$VM.Id -ne [guid]$machine.vm_id -or $VM.Name -cne $name -or
        $VM.Generation -ne 2 -or [string]$VM.State -cne $ExpectedState) {
        throw 'Expected the identified Generation 2 lab in the specified power state.'
    }
    $expected = Join-Path $Lab ($name + '.vhdx')
    if ($Drives.Count -ne 1 -or $Drives[0].Path -ne $expected -or
        [guid]$Disk.DiskIdentifier -ne [guid]$machine.disk_id -or $Disk.ParentPath -or
        $Adapters.Count -ne 1 -or [guid]$Adapters[0].SwitchId -ne [guid]$machine.switch_id -or
        [guid]$Switch.Id -ne [guid]$machine.switch_id -or [string]$Switch.SwitchType -ne 'Internal' -or
        [string]$Firmware.SecureBoot -ne 'On' -or
        [string]$Firmware.SecureBootTemplate -ne 'MicrosoftUEFICertificateAuthority') {
        throw 'Check the lab disk ID, internal NAT switch and Linux Secure Boot template.'
    }
    if ($ExpectedState -eq 'Running' -and
        [string]$VM.Heartbeat -notin @('OkApplicationsHealthy','OkApplicationsUnknown')) {
        throw 'Lab heartbeat is not healthy. Pause the trial.'
    }
}

function Confirm-LocalAILabVM {
    param([string]$Lab, $Record, [ValidateSet('Off','Running')][string]$ExpectedState)
    $machine = $Record.machine
    $vm = Get-VM -Id ([guid]$machine.vm_id) -ErrorAction Stop
    $drives = @(Get-VMHardDiskDrive -VM $vm)
    $expected = Join-Path $Lab ('LocalAI-Lab-' + $machine.lab_id.Substring(0,12) + '.vhdx')
    if ($drives.Count -ne 1 -or $drives[0].Path -ne $expected -or
        (Get-Item -LiteralPath $expected).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Refusing an unexpected VM disk.'
    }
    $disk = Get-VHD -Path $expected
    $adapters = @(Get-VMNetworkAdapter -VM $vm)
    $switch = Get-VMSwitch -Id ([guid]$machine.switch_id)
    $firmware = Get-VMFirmware -VM $vm
    Test-LocalAILabConfiguration $Lab $Record $ExpectedState $vm $drives $disk $adapters $switch $firmware
    return $vm
}

function Confirm-LocalAILabGuest {
    param([string]$Lab, $Record)
    $mode = $Record.mode
    if ($mode -cnotin @('dev','deploy','restore')) { throw 'Unexpected guest mode.' }
    foreach ($file in @('guest-ip.txt','known_hosts','identity')) {
        $item = Get-Item -LiteralPath (Join-Path $Lab $file) -Force
        if ($item.PSIsContainer -or $item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Refusing linked SSH configuration.'
        }
    }
    $ip = (Get-Content -LiteralPath (Join-Path $Lab 'guest-ip.txt') -Raw).Trim()
    if ($ip -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.)' -or
        [ipaddress]::Parse($ip).ToString() -cne $ip) { throw 'Expected the private lab SSH address.' }
    $aliasName = 'localai-lab-' + $Record.machine.lab_id.Substring(0,12)
    $known = (Join-Path $Lab 'known_hosts').Replace('\','/')
    $sshArgs = @('-F','NUL','-T','-i',(Join-Path $Lab 'identity'),'-o','BatchMode=yes',
        '-o','IdentitiesOnly=yes','-o','ClearAllForwardings=yes','-o','StrictHostKeyChecking=yes',
        '-o','UpdateHostKeys=no','-o','GlobalKnownHostsFile=NUL','-o',('UserKnownHostsFile="' + $known + '"'),
        '-o',("HostKeyAlias=$aliasName"),'-o','ConnectTimeout=6',"labowner@$ip",
        "sudo -n /usr/bin/python3 -IB /var/lib/localai/$mode/release/tests/integration/lab.py check $mode")
    $verified = @(& ssh.exe @sshArgs)
    if ($LASTEXITCODE -ne 0 -or $verified.Count -ne 1 -or $verified[0] -cne $Record.digest) {
        throw 'Host and guest disagree on the VM, release, installation, volume or origins.'
    }
}

function Get-LocalAILabCapacity {
    param([string]$Lab)
    $memory = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
    $disk = Get-PSDrive -Name ([IO.Path]::GetPathRoot($Lab).Substring(0,1))
    [pscustomobject]@{
        FreeCommitMiB = [math]::Floor(($memory.CommitLimit - $memory.CommittedBytes) / 1MB)
        FreeRAMMiB = [long]$memory.AvailableMBytes
        DiskFreeMiB = [math]::Floor($disk.Free / 1MB)
    }
}

function Confirm-LocalAILabCapacity {
    param($Capacity, [long]$BootMiB=0, [long]$GrowthMiB=0, [long]$WorkMiB=0)
    # Keep a separate host reserve after startup, hypervisor overhead and any planned work.
    $margin = if ($BootMiB) { 5120 } else { 4096 }
    $need = $BootMiB + $WorkMiB + $margin
    if ($BootMiB -lt 0 -or $GrowthMiB -lt 0 -or $WorkMiB -lt 0 -or
        $Capacity.FreeCommitMiB -lt $need -or $Capacity.FreeRAMMiB -lt $need -or
        $Capacity.DiskFreeMiB -lt (12288 + $GrowthMiB)) {
        throw 'Insufficient lab headroom. Pause before starting any more work.'
    }
}

function Confirm-LocalAIWorkerBindings {
    param([string]$Profile)
    if (!$Profile -or ![IO.Path]::IsPathFullyQualified($Profile)) { throw 'Supply the private role profile.' }
    $settings = Get-Content -LiteralPath $Profile -Raw | ConvertFrom-Json -AsHashtable
    $status = & tailscale.exe status --json
    if ($LASTEXITCODE) { throw 'Cannot check private network identity.' }
    $network = $status | ConvertFrom-Json -AsHashtable
    $peers = @($network.Peer.Values | Where-Object { $_.TailscaleIPs -contains $settings.guest })
    if ($network.BackendState -ne 'Running' -or $settings.version -ne 2 -or
        $peers.Count -ne 1 -or $peers[0].ID -cne $settings.guest_id) { throw 'Wrong application node.' }
    $count = 0
    foreach ($role in $settings.roles.Keys) {
        $dest = $settings.roles[$role]
        if ($role -cnotin @('llama-cpp','comfyui') -or $dest.port -ne @{'llama-cpp'=8443;'comfyui'=8444}[$role]) {
            throw 'Wrong role or port.'
        }
        if ($dest.peer_id -cne $network.Self.ID) { continue }
        $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $dest.port)
        if ($network.Self.TailscaleIPs -notcontains $dest.host -or $listeners.Count -ne 1 -or
            $listeners[0].LocalAddress -ne '127.0.0.1') {
            throw 'Expected a single Windows loopback gateway and matching private node.'
        }
        $count++
    }
    if (!$count) { throw 'No registered worker on this node.' }
}
