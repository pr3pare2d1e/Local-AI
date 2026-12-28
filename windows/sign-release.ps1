#requires -Version 7.2
# Called by the local launcher only after verifying shutdown of this exact run.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Root,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{32}$')][string]$Run
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$spec = Get-Content -LiteralPath (Join-Path $Root 'worker.json') -Raw | ConvertFrom-Json
$record = [ordered]@{version=1;installation=$spec.installation;mode=$spec.mode;role='comfyui';device=$spec.device;run=$Run;stopped=$true}
$data = [Text.Encoding]::UTF8.GetBytes(($record | ConvertTo-Json -Compress))
$key = [Security.Cryptography.RSA]::Create()
try {
    $key.ImportFromPem([IO.File]::ReadAllText((Join-Path $Root 'launcher/signing.key')))
    $signature = $key.SignData($data, [Security.Cryptography.HashAlgorithmName]::SHA256,
        [Security.Cryptography.RSASignaturePadding]::Pkcs1)
} finally { $key.Dispose() }
$envelope = @{payload=[Convert]::ToBase64String($data);signature=[Convert]::ToBase64String($signature)}
$path = Join-Path $Root 'outbox/release.json'
if (Test-Path -LiteralPath $path) { throw 'Previous stop must be acknowledged before signing a new one' }
$temp = Join-Path $Root ('outbox/' + [Guid]::NewGuid().ToString('N') + '.tmp')
[IO.File]::WriteAllText($temp, ($envelope | ConvertTo-Json -Compress))
[IO.File]::Move($temp, $path)
