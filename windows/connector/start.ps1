#requires -Version 7.2
param([Parameter(Mandatory)][string]$Root)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (!$IsWindows -or $Root -notmatch '^[a-zA-Z]:[\\/]' -or $Root.Substring(2).Contains(':')) {
    throw 'Use the absolute Windows path of the paired directory.'
}
$Root = [IO.Path]::GetFullPath($Root)
$repo = Split-Path (Split-Path $PSScriptRoot)
if ($Root.StartsWith($repo, 'OrdinalIgnoreCase') -or $Root -match '(?i)[\\/]OneDrive[^\\/]*[\\/]') {
    throw 'The connector must run outside the checkout and synced folders.'
}
$allowed = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18')
function Confirm-ConnectorPath([string]$Path, [bool]$Shared) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Refusing a linked connector path.'
    }
    $acl = Get-Acl -LiteralPath $Path
    $sid = [Security.Principal.SecurityIdentifier]
    if ($acl.GetOwner($sid).Value -notin $allowed) { throw 'Unexpected connector path owner.' }
    foreach ($entry in $acl.GetAccessRules($true, $true, $sid)) {
        if ($entry.AccessControlType -ne 'Allow' -or $entry.IdentityReference.Value -in $allowed) { continue }
        if (!$Shared -or $entry.IdentityReference.Value -ne 'S-1-5-12') {
            throw 'Use the private directory created by pairing.'
        }
    }
}
foreach ($item in '', 'launcher', 'launcher/signing.key', 'gateway', 'gateway/server.key') {
    Confirm-ConnectorPath (Join-Path $Root $item) $false
}
$marker = Join-Path $Root 'connector.pid'
if (Test-Path -LiteralPath $marker) { throw 'Check the previous connector before starting another one.' }
if (!(Test-Path -LiteralPath "$Root\connector-runtime")) {
    $null = New-Item -ItemType Directory -Path "$Root\connector-runtime"
}
$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$launcher = Join-Path $PSScriptRoot 'restricted.py'
& $python -IBS $launcher $Root --check
if ($LASTEXITCODE) { throw 'Check connector paths and files before starting.' }
foreach ($name in 'connector', 'acks', 'outbox', 'connector-runtime') {
    $dir = Join-Path $Root $name
    Confirm-ConnectorPath $dir $true
    # Restricted tokens must pass both the ordinary user and restricted SID checks.
    $access = if ($name -eq 'acks') { 'M' } else { 'RX' }
    & icacls.exe $dir '/grant:r' "*S-1-5-12:(OI)(CI)$access" | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot set connector permissions.' }
}
$lock = [IO.File]::Open($marker, 'CreateNew', 'Write', 'None')
try {
    $result = & $python -IBS $launcher $Root
    if ($LASTEXITCODE -or !$result) { throw 'The restricted connector failed to start.' }
    $child = Get-Process -Id ([int]$result)
    $record = @{ pid=$child.Id; started=$child.StartTime.ToUniversalTime().Ticks }
    $lock.Write([Text.Encoding]::ASCII.GetBytes(($record | ConvertTo-Json -Compress)))
    $lock.Flush($true)
} catch {
    $lock.Dispose()
    Remove-Item -LiteralPath $marker
    throw
} finally {
    $lock.Dispose()
}
Write-Output $child.Id
