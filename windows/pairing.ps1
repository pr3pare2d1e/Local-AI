#requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Request','Accept')][string]$Action,
    [Parameter(Mandatory)][string]$Root,
    [string]$Response
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Root = [IO.Path]::GetFullPath($Root)
if ($Root.StartsWith([IO.Path]::GetFullPath((Split-Path $PSScriptRoot)) + '\', 'OrdinalIgnoreCase') -or
    $Root -match '(?i)[\\/]OneDrive[^\\/]*[\\/]') { throw 'Store worker keys outside the checkout and OneDrive.' }
function Write-PrivateText([string]$Name, [string]$Value) {
    $path = Join-Path $Root $Name
    $out = [IO.File]::Open($path, 'CreateNew', 'Write', 'None')
    try { $out.Write([Text.Encoding]::ASCII.GetBytes($Value + [char]10)) }
    finally { $out.Dispose() }
}
if ($Action -eq 'Request') {
    $devices = @(& nvidia-smi.exe --query-gpu=uuid --format=csv,noheader)
    if ($LASTEXITCODE -or $devices.Length -ne 1 -or $devices[0] -cnotmatch '^GPU-[a-f0-9-]{36}$') {
        throw 'Expected exactly one Windows GPU'
    }
    if (Test-Path -LiteralPath $Root) { throw 'Use a fresh pairing directory' }
    $null = New-Item -ItemType Directory -Path $Root
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $Root '/inheritance:r' '/grant:r' ("*" + $sid + ":(OI)(CI)F") '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE) { throw 'Failed to restrict pairing directory' }
    foreach ($sub in 'connector','gateway','launcher','outbox','acks') {
        $null = New-Item -ItemType Directory -Path (Join-Path $Root $sub)
    }
    $req = @{ device = $devices[0]; version = 1 }
    foreach ($entry in @(
        @{name='gateway'; key='gateway/server.key'; cn='worker-comfyui'},
        @{name='connector'; key='connector/client.key'; cn='connector.localai.test'},
        @{name='signer'; key='launcher/signing.key'; cn='windows-release'}
    )) {
        $rsa = [Security.Cryptography.RSA]::Create(3072)
        try {
            Write-PrivateText $entry.key $rsa.ExportPkcs8PrivateKeyPem()
            $csr = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
                'CN=' + $entry.cn, $rsa, [Security.Cryptography.HashAlgorithmName]::SHA256,
                [Security.Cryptography.RSASignaturePadding]::Pkcs1)
            $req[$entry.name] = $csr.CreateSigningRequestPem()
        } finally { $rsa.Dispose() }
    }
    Write-PrivateText 'request.json' (ConvertTo-Json $req)
    Write-Output 'Transfer request.json only to the trusted VM administrator.'
} else {
    $result = Get-Content -LiteralPath $Response -Raw | ConvertFrom-Json
    $orig = Get-Content -LiteralPath (Join-Path $Root 'request.json') -Raw | ConvertFrom-Json
    if ($result.worker.device -cne $orig.device -or $result.worker.version -ne 1) { throw 'Wrong pairing response' }
    foreach ($part in 'gateway','connector') {
        $base = if ($part -eq 'gateway') { 'server' } else { 'client' }
        $cert = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem(
            $result.$part.cert, [IO.File]::ReadAllText((Join-Path $Root "$part/$base.key")))
        $cert.Dispose()
    }
    foreach ($part in 'gateway','connector') {
        $base = if ($part -eq 'gateway') { 'server' } else { 'client' }
        Write-PrivateText "$part/$base.crt" $result.$part.cert
        Write-PrivateText "$part/ca.crt" $result.$part.ca
    }
    Write-PrivateText 'worker.json' ($result.worker | ConvertTo-Json -Depth 5)
    Write-Output 'Pairing saved. The image worker has not been started.'
}
