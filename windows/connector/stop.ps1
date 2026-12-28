#requires -Version 7.2
param([Parameter(Mandatory)][string]$Root)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path -LiteralPath $Root).ProviderPath
$marker = Join-Path $Root 'connector.pid'
if (!(Test-Path -LiteralPath $marker)) { return }
$file = Get-Item -LiteralPath $marker -Force
if ($file.PSIsContainer -or $file.Attributes -band [IO.FileAttributes]::ReparsePoint -or $file.Length -gt 256) {
    throw 'Unexpected connector process record.'
}
$record = Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json
$child = Get-Process -Id ([int]$record.pid) -ErrorAction SilentlyContinue
if ($null -ne $child -and $child.StartTime.ToUniversalTime().Ticks -eq $record.started) {
    if ($child.Path -ne (Join-Path $Root 'connector-runtime/python.exe')) {
        throw 'Unexpected connector binary. Verify before stopping.'
    }
    $child.Kill()
    if (!$child.WaitForExit(5000)) { throw 'Could not verify connector termination.' }
}
Remove-Item -LiteralPath $marker
