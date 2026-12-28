#requires -Version 7.2
# Parse and resolve a synthetic configuration. Never create a container or open a listener.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repo = Split-Path $PSScriptRoot
Push-Location $repo
$values = @{
    LOCALAI_OWNER = 'a' * 24
    LOCALAI_RUN = 'b' * 32
    LOCALAI_START_MS = '1'
    LOCALAI_DEVICE = 'GPU-00000000-0000-0000-0000-000000000001'
    LOCALAI_DRIVER = '0.0'
    LOCALAI_IMAGE_ID = 'sha256:' + ('a' * 64)
    LOCALAI_ROOT = Join-Path $env:TEMP 'localai-config-only'
    LOCALAI_MODEL = Join-Path $env:TEMP 'localai-config-only\fixture.safetensors'
}
$previous = @{}
try {
    foreach ($name in Get-Content -LiteralPath 'sources.list') {
        if (!$name.EndsWith('.ps1')) { continue }
        $errors = $null
        $tokens = $null
        $null = [Management.Automation.Language.Parser]::ParseFile(
            (Join-Path $repo $name), [ref]$tokens, [ref]$errors)
        if ($errors.Count) { throw "Invalid PowerShell syntax in $name" }
    }
    & python.exe -IB -c "import sys;sys.path.insert(0,'scripts/lib');import source; print('Verified source inventory:',len(list(source.entries())))"
    if ($LASTEXITCODE) { throw 'Source check failed' }
    & (Join-Path $PSScriptRoot 'test-capacity.ps1')
    & (Join-Path $repo 'scripts/test/lab-host.ps1')
    foreach ($script in Get-ChildItem -LiteralPath (Join-Path $repo 'tests/e2e') -Filter '*.cjs' -File) {
        & node.exe --check $script.FullName
        if ($LASTEXITCODE) { throw 'Browser script syntax check failed.' }
    }
    & node.exe scripts/test/lab-target.cjs
    if ($LASTEXITCODE) { throw 'Browser isolation check failed.' }
    foreach ($key in $values.Keys) {
        $previous[$key] = [Environment]::GetEnvironmentVariable($key)
        [Environment]::SetEnvironmentVariable($key, $values[$key])
    }
    $config = & docker.exe --context desktop-linux compose -p localai-config-only --env-file NUL -f windows/worker/compose.yml config --format json
    if ($LASTEXITCODE) { throw 'Windows GPU Compose validation failed' }
    $stack = $config | ConvertFrom-Json -AsHashtable
    $items = $stack.services
    $policy = @($items.gateway.volumes | Where-Object target -eq '/opt/localai/policy.py')
    if ($policy.Count -ne 1 -or $policy[0].type -ne 'bind' -or !$policy[0].read_only -or
        [IO.Path]::GetFullPath($policy[0].source) -ne (Join-Path $repo 'docker/gpu/policy.py')) {
        throw 'Gateway must bind the verified shared worker policy read-only.'
    }
    if ($items.Count -ne 2 -or $items.comfyui.Contains('ports') -or $items.gateway.ports.Count -ne 1 -or
        $items.gateway.ports[0].host_ip -ne '127.0.0.1' -or $items.gateway.ports[0].published -ne '22433' -or
        $items.gateway.ports[0].target -ne 8443 -or !$stack.networks.images.internal -or
        $items.comfyui.networks.Count -ne 1 -or !$items.comfyui.networks.Contains('images') -or
        $items.comfyui.deploy.resources.reservations.devices[0].driver -ne 'nvidia' -or
        $items.gateway.Contains('deploy') -or $config -match 'docker\.sock|docker_engine|signing\.key') {
        throw 'Unexpected gateway, GPU or network configuration'
    }
    foreach ($service in $items.Values) {
        if (!$service.read_only -or $service.restart -ne 'no' -or $service.logging.driver -ne 'none' -or
            $service.user -ne '10001:10001' -or $service.image -ne $values.LOCALAI_IMAGE_ID) {
            throw 'Check worker identity and isolation'
        }
        foreach ($mount in $service.volumes) {
            if ($mount.type -eq 'bind' -and !$mount['read_only']) { throw 'Unexpected writable bind' }
        }
    }
    Write-Output 'Windows scripts and isolated GPU Compose configuration verified.'
} finally {
    foreach ($key in $previous.Keys) { [Environment]::SetEnvironmentVariable($key, $previous[$key]) }
    Pop-Location
}
