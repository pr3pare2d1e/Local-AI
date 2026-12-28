# No real Docker call, system change or unrelated process handle.
#requires -Version 7.2
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'worker/capacity.ps1')

function Get-CimInstance {
    if ($null -eq $script:commit) { throw 'Test counter unavailable' }
    [pscustomobject]@{CommitLimit = 10GB; CommittedBytes = 10GB - $script:commit}
}
function Get-PSDrive { [pscustomobject]@{Free = $script:free} }

function New-TestPreparation([bool]$Done, [int]$Code) {
    $item = [pscustomobject]@{HasExited=$Done; ExitCode=$Code; Killed=$false; Disposed=$false; Attempts=0}
    $item | Add-Member ScriptMethod WaitForExit {
        param($Timeout)
        if (++$this.Attempts -gt 2) { throw 'Guard did not interrupt preparation.' }
        $this.HasExited
    }
    $item | Add-Member ScriptMethod Kill { param($Tree) $this.Killed=$Tree; $this.HasExited=$true }
    $item | Add-Member ScriptMethod Dispose { $this.Disposed=$true }
    return $item
}

$script:free = 10GB
$script:commit = 3GB
Confirm-PreparationCapacity
foreach ($case in @(
    @{Free=10GB; Commit=3GB; Done=$true; Code=0; Success=$true}
    @{Free=10GB; Commit=3GB; Done=$true; Code=1; Success=$false}
    @{Free=10GB; Commit=712MB; Done=$false; Code=0; Success=$false}
    @{Free=1GB; Commit=3GB; Done=$false; Code=0; Success=$false}
    @{Free=10GB; Commit=$null; Done=$false; Code=0; Success=$false}
    @{Free=10GB; Commit=712MB; Done=$true; Code=0; Success=$false}
)) {
    $script:free = $case.Free
    $script:commit = $case.Commit
    $child = New-TestPreparation $case.Done $case.Code
    $passed = $false
    try { Wait-WorkerPreparation $child; $passed = $true } catch {
        if ($_.Exception.Message -notmatch '^(Pause CUDA|Docker preparation failed|Test counter unavailable)') { throw }
    }
    if ($passed -ne $case.Success -or !$child.Disposed -or $child.Killed -ne (!$case.Done)) {
        throw 'Unexpected preparation guard result.'
    }
}
Write-Output 'Windows preparation guard passed six isolated cases.'
