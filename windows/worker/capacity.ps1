# Guard just the local, owner-launched Docker preparation process.
# Do not put a capacity check on Status, Stop, Reconcile or remote health.
function Confirm-PreparationCapacity {
    $memory = Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Memory -Property CommitLimit,CommittedBytes -ErrorAction Stop
    $free = (Get-PSDrive -Name C -ErrorAction Stop).Free
    if ($null -eq $memory.CommitLimit -or $null -eq $memory.CommittedBytes -or
        $memory.CommitLimit -lt $memory.CommittedBytes -or
        ($memory.CommitLimit - $memory.CommittedBytes) -lt 1GB -or $free -lt 2GB) {
        throw 'Pause CUDA preparation. Check Windows commit headroom and disk space before retrying.'
    }
}

function Invoke-GuardedPreparation([string[]]$DockerArguments) {
    if (!$DockerArguments -or $DockerArguments[0] -cnotin 'load','build') {
        throw 'Expected a CUDA image build or import.'
    }
    Confirm-PreparationCapacity
    $start = [Diagnostics.ProcessStartInfo]::new((Get-Command docker.exe -CommandType Application | Select-Object -First 1).Source)
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    foreach ($token in (@('--context', 'desktop-linux') + $DockerArguments)) {
        $start.ArgumentList.Add($token)
    }
    Wait-WorkerPreparation ([Diagnostics.Process]::Start($start))
}

function Wait-WorkerPreparation($child) {
    try {
        while (!$child.WaitForExit(1000)) { Confirm-PreparationCapacity }
        if ($child.ExitCode -ne 0) { throw "Docker preparation failed ($($child.ExitCode))." }
        Confirm-PreparationCapacity
    } finally {
        # The daemon can take time to release cache. Never restart Docker,
        # shut down WSL, clean the shared cache or resubmit the operation.
        try {
            if (!$child.HasExited) {
                try { $child.Kill($true) } catch [InvalidOperationException] {
                    if (!$child.HasExited) { throw }
                }
                if (!$child.WaitForExit(10000)) { throw 'Check the interrupted Docker preparation locally.' }
            }
        } finally { $child.Dispose() }
    }
}
