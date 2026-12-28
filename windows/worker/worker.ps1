#requires -Version 7.2
<#
  Local, owner-invoked management only. The connector has no command channel.
  Prepare builds the locked Linux image. For a verified offline import, pass
  -Archive and the trusted -Sha256 from the corresponding Linux build.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Prepare','Start','Status','Stop','Reconcile')][string]$Action,
    [Parameter(Mandatory)][string]$Root,
    [string]$Model,
    [string]$Archive,
    [ValidatePattern('^sha256:[a-f0-9]{64}$')][string]$PreparedImage,
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'capacity.ps1')
$Root = (Resolve-Path -LiteralPath $Root).Path
$repo = Split-Path (Split-Path $PSScriptRoot)
$source = Join-Path $repo 'docker/comfyui'
$tag = 'localai-windows-comfyui:cu128-v0500'
$prepared = Join-Path $Root 'launcher/prepared.json'
$record = Join-Path $Root 'launcher/assignment.json'
$release = Join-Path $Root 'outbox/release.json'
$connector = Join-Path (Split-Path $PSScriptRoot) 'connector'
$owner = Get-Content -LiteralPath (Join-Path $Root 'worker.json') -Raw | ConvertFrom-Json
$manifest = Get-Content -LiteralPath (Join-Path $repo 'models/manifest.json') -Raw | ConvertFrom-Json
if (!$IsWindows -or $Root.StartsWith($repo, 'OrdinalIgnoreCase') -or
    $Root -match '(?i)[\\/]OneDrive[^\\/]*[\\/]' -or $owner.version -ne 1 -or
    $owner.installation -cnotmatch '^[a-f0-9]{24}$' -or
    $owner.mode -cnotin 'dev','deploy','restore' -or
    $owner.device -cnotmatch '^GPU-[a-f0-9-]{36}$' -or
    $owner.contract -cnotmatch '^[a-f0-9]{64}$' -or
    $owner.model_sha256 -cne $manifest.image.files.'sd_turbo.safetensors'[1]) {
    throw 'Check the pairing and protected worker directory.'
}

function Confirm-WorkerAccess([string]$Path) {
    $allowed = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18')
    $acl = Get-Acl -LiteralPath $Path
    $sid = [Security.Principal.SecurityIdentifier]
    if ($acl.GetOwner($sid).Value -notin $allowed -or
        (Get-Item -LiteralPath $Path).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Use a protected, owner-controlled local path.'
    }
    foreach ($entry in $acl.GetAccessRules($true, $true, $sid)) {
        if ($entry.AccessControlType -eq 'Allow' -and $entry.IdentityReference.Value -notin $allowed) {
            throw 'Only the owner and SYSTEM may access private worker files.'
        }
    }
}

Confirm-WorkerAccess $Root
foreach ($part in 'worker.json','launcher','launcher/signing.key','gateway','gateway/server.key') {
    Confirm-WorkerAccess (Join-Path $Root $part)
}

function Invoke-WorkerDocker {
    & docker.exe --context desktop-linux @args
    if ($LASTEXITCODE) { throw "Local Docker command failed ($LASTEXITCODE)" }
}

$endpoint = & docker.exe context inspect desktop-linux --format '{{.Endpoints.docker.Host}}'
if ($LASTEXITCODE -or $endpoint -cne 'npipe:////./pipe/dockerDesktopLinuxEngine' -or
    (Invoke-WorkerDocker info --format '{{.OSType}} {{.KernelVersion}}') -notmatch '^linux .*WSL2') {
    throw 'Use the local Docker Desktop Linux engine with WSL 2.'
}

function Get-WorkerHash([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

function Save-WorkerRecord([string]$Path, $Data) {
    $tmp = $Path + '.' + [guid]::NewGuid().ToString('N')
    $out = [IO.File]::Open($tmp, 'CreateNew', 'Write', 'None')
    try {
        $out.Write([Text.Encoding]::UTF8.GetBytes(($Data | ConvertTo-Json -Depth 8 -Compress)))
        $out.Flush($true)
    } finally { $out.Dispose() }
    [IO.File]::Move($tmp, $Path, $true)
}

function Get-WorkerDevice {
    $devices = @(nvidia-smi.exe --query-gpu=uuid,driver_version,memory.free --format=csv,noheader,nounits)
    if ($LASTEXITCODE -or $devices.Length -ne 1) { throw 'One GPU must be visible to Windows.' }
    $parts = $devices[0] -split ',\s*'
    if ($parts.Count -ne 3 -or $parts[0] -cne $owner.device -or $parts[1] -notmatch '^[\d.]+$') {
        throw 'GPU does not match this pairing.'
    }
    if ([int]$parts[2] -lt 3072) { throw 'Insufficient available VRAM for startup.' }
    return $parts[1]
}

function Get-WorkerInputs {
    $files = [ordered]@{}
    foreach ($name in 'Dockerfile','requirements.lock','torch.cuda.lock') {
        $files[$name] = Get-WorkerHash (Join-Path $source $name)
    }
    $files['policy.py'] = Get-WorkerHash (Join-Path $repo 'docker/gpu/policy.py')
    foreach ($name in 'worker.ps1','capacity.ps1','gpu.py','gateway.py','compose.yml') {
        $files[$name] = Get-WorkerHash (Join-Path $PSScriptRoot $name)
    }
    foreach ($name in 'generate','generate.nodes','edit','edit.nodes','recolor','darken') {
        $file = "$name.json"
        $digest = Get-WorkerHash (Join-Path $source "workflows/$file")
        if ($owner.workflows.$file -cne $digest) { throw "Mismatched workflow $name" }
        $files[$file] = $digest
    }
    $files.config = Get-WorkerHash (Join-Path $Root 'worker.json')
    return ($files | ConvertTo-Json -Compress)
}

function New-WorkerRuntime([string]$Run, [string]$Inputs) {
    # Running containers never track edits made to a live source checkout.
    $base = Join-Path $Root "launcher/runtime-$Run"
    if (Test-Path -LiteralPath $base) { throw 'Existing worker run directory.' }
    $null = New-Item -ItemType Directory -Path $base
    $expected = ConvertFrom-Json $Inputs
    foreach ($part in 'windows/worker','docker/gpu','docker/comfyui/workflows') {
        $folder = Join-Path $base $part
        $null = New-Item -ItemType Directory -Path $folder -Force
        $names = if ($part -eq 'windows/worker') {
            'compose.yml','gateway.py','gpu.py'
        } elseif ($part -eq 'docker/gpu') {
            'policy.py'
        } else {
            'generate.json','generate.nodes.json','edit.json','edit.nodes.json','recolor.json','darken.json'
        }
        foreach ($name in $names) {
            $destination = Join-Path $folder $name
            [IO.File]::Copy((Join-Path $repo "$part/$name"), $destination)
            if ((Get-WorkerHash $destination) -cne $expected.$name) {
                throw 'Worker sources changed during preparation.'
            }
        }
    }
    return (Join-Path $base 'windows/worker/compose.yml')
}

function Confirm-WorkerImage([string]$Image, [string]$Inputs) {
    $expected = ConvertFrom-Json $Inputs
    $verify = @'
import hashlib,sys
from pathlib import Path
for file, digest in zip(("requirements.lock", "torch.lock"), sys.argv[1:], strict=True):
    if hashlib.sha256((Path("/opt") / file).read_bytes()).hexdigest() != digest:
        raise SystemExit("Unexpected dependency lock in CUDA image.")
'@
    Invoke-WorkerDocker run --rm --pull never --network none --read-only --user 10001:10001 --cap-drop ALL `
        --security-opt no-new-privileges=true --entrypoint python $Image -IBc $verify `
        $expected.'requirements.lock' $expected.'torch.cuda.lock'
}

function Get-WorkerContainers {
    $ids = @(Invoke-WorkerDocker ps -aq --filter label=com.docker.compose.project=localai-win-images)
    $deviceUsers = @(Invoke-WorkerDocker ps -q --filter "label=io.localai.windows.device=$($owner.device)")
    if (@($deviceUsers | Where-Object { $_ -notin $ids }).Count) {
        throw 'Another LocalAI worker claims the same device.'
    }
    if (!$ids.Count) { return }
    $items = Invoke-WorkerDocker inspect @ids | ConvertFrom-Json
    foreach ($item in $items) {
        $labels = $item.Config.Labels
        $role = $labels.'com.docker.compose.service'
        if ($labels.'io.localai.windows.owner' -cne $owner.installation -or
            $labels.'io.localai.windows.device' -cne $owner.device -or
            $role -notin 'gateway','comfyui' -or $item.HostConfig.RestartPolicy.Name -ne 'no') {
            throw 'Unexpected worker identity or automatic restart policy.'
        }
        $ports = $item.HostConfig.PortBindings
        $exposed = @($ports.PSObject.Properties | Where-Object MemberType -eq NoteProperty)
        if (($role -eq 'comfyui' -and $exposed.Count) -or
            ($role -eq 'gateway' -and ($exposed.Count -ne 1 -or $exposed[0].Name -ne '8443/tcp' -or
                $ports.'8443/tcp'.Count -ne 1 -or $ports.'8443/tcp'[0].HostIp -ne '127.0.0.1' -or
                $ports.'8443/tcp'[0].HostPort -ne '22433'))) {
            throw 'Unexpected port mapping for image worker.'
        }
        $health = if ($item.State.PSObject.Properties['Health']) { $item.State.Health.Status } else { 'unknown' }
        [pscustomobject]@{role=$role; id=$item.Id; run=$labels.'io.localai.windows.run'
            started=$item.State.StartedAt; image=$item.Image; state=$item.State.Status; health=$health}
    }
}

function Confirm-Assignment($Current, $Items) {
    if ($Current.owner -cne $owner.installation -or $Current.device -cne $owner.device -or
        $Current.run -cnotmatch '^[a-f0-9]{32}$' -or $Items.Count -ne 2 -or
        @($Items.role | Sort-Object -Unique).Count -ne 2) { throw 'Assignment cannot be verified.' }
    foreach ($item in $Items) {
        $old = @($Current.items | Where-Object role -eq $item.role)
        if ($old.Count -ne 1 -or $item.run -cne $Current.run -or $item.id -cne $old[0].id -or
            $item.started -cne $old[0].started -or $item.image -cne $Current.image) {
            throw 'Worker identity changed. Retain reservation and inspect locally.'
        }
    }
}

function Publish-WorkerStop($Current) {
    foreach ($name in 'acks','outbox') {
        if ((Get-Item -LiteralPath (Join-Path $Root $name)).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Unexpected release directory link.'
        }
    }
    if (!(Test-Path -LiteralPath $release)) {
        & (Join-Path (Split-Path $PSScriptRoot) 'sign-release.ps1') -Root $Root -Run $Current.run
    }
    $info = Get-Item -LiteralPath $release
    if ($info.Attributes -band [IO.FileAttributes]::ReparsePoint -or $info.Length -gt 8192) {
        throw 'Unexpected shutdown record.'
    }
    $receipt = Get-Content -LiteralPath $release -Raw | ConvertFrom-Json
    $bytes = [Convert]::FromBase64String($receipt.payload)
    $rsa = [Security.Cryptography.RSA]::Create()
    try {
        $rsa.ImportFromPem([IO.File]::ReadAllText((Join-Path $Root 'launcher/signing.key')))
        if (!$rsa.VerifyData($bytes, [Convert]::FromBase64String($receipt.signature),
                [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)) {
            throw 'Invalid release signature.'
        }
    } finally { $rsa.Dispose() }
    $data = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
    if ($data.run -cne $Current.run -or $data.installation -cne $owner.installation -or
        $data.version -ne 1 -or $data.role -cne 'comfyui' -or $data.mode -cne $owner.mode -or
        $data.device -cne $owner.device -or $data.stopped -ne $true) { throw 'Wrong release record.' }
    $digest = Get-WorkerHash $release
    $ack = Join-Path $Root "acks/release-$digest.ack"
    $marker = Join-Path $Root 'connector.pid'
    if (Test-Path -LiteralPath $marker) {
        $pidRecord = Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json
        $child = Get-Process -Id $pidRecord.pid -ErrorAction SilentlyContinue
        if (!$child -or $child.StartTime.ToUniversalTime().Ticks -ne $pidRecord.started) {
            & (Join-Path $connector 'stop.ps1') -Root $Root
        }
    }
    if (!(Test-Path -LiteralPath $marker)) {
        & (Join-Path $connector 'start.ps1') -Root $Root
    }
    for ($i=0; $i -lt 30 -and !(Test-Path -LiteralPath $ack); $i++) { Start-Sleep -Seconds 1 }
    if (!(Test-Path -LiteralPath $ack) -or
        (Get-Item -LiteralPath $ack).Attributes -band [IO.FileAttributes]::ReparsePoint -or
        (Get-Item -LiteralPath $ack).Length -ne 64 -or [IO.File]::ReadAllText($ack) -cne $digest) {
        throw 'Shutdown recorded. Restore the connection and run Reconcile for delivery.'
    }
    & (Join-Path $connector 'stop.ps1') -Root $Root
    [IO.File]::Move($release, (Join-Path $Root "launcher/receipt-$digest.json"))
    [IO.File]::Move($record, (Join-Path $Root "launcher/stopped-$digest.json"))
    # Clear only this recorded, acknowledged pair, allowing a later pairing.
    $stopped = @($Current.items.id)
    Invoke-WorkerDocker rm @stopped
    Write-Output 'Verified stop delivered. Check Ubuntu release status before reassignment.'
}

$guard = [Threading.Mutex]::new($false, 'Local\LocalAI-Windows-Image-Launcher')
if (!$guard.WaitOne(0)) { throw 'Another local launcher operation is active.' }
try {
    $items = @(Get-WorkerContainers)
    $assigned = Test-Path -LiteralPath $record
    if ($Action -eq 'Status') {
        $items
        Write-Output "Assignment recorded: $assigned. Release pending: $(Test-Path -LiteralPath $release)."
        return
    }
    if ($Action -in 'Stop','Reconcile') {
        if (!$assigned) { throw 'No worker assignment to verify.' }
        $current = Get-Content -LiteralPath $record -Raw | ConvertFrom-Json
        if ($current.phase -eq 'starting') {
            if ($Action -ne 'Reconcile' -or (Test-Path -LiteralPath (Join-Path $Root 'connector.pid')) -or
                $current.owner -cne $owner.installation -or $current.device -cne $owner.device -or
                $current.run -cnotmatch '^[a-f0-9]{32}$') {
                throw 'Check the incomplete startup, then run Reconcile.'
            }
            # The connector cannot have started in this phase. Check every
            # label and image before retiring only the interrupted attempt.
            foreach ($item in $items) {
                if ($item.run -cne $current.run -or $item.image -cne $current.image) {
                    throw 'Different worker found. Retain the assignment.'
                }
            }
            foreach ($item in $items) {
                if ($item.state -eq 'running') { Invoke-WorkerDocker stop --timeout 45 $item.id }
                Invoke-WorkerDocker rm $item.id
            }
            if (@(Get-WorkerContainers).Count) { throw 'A replacement worker was detected.' }
            [IO.File]::Move($record, (Join-Path $Root "launcher/aborted-$($current.run).json"))
            Write-Output 'Removed unconnected startup attempt.'
            return
        }
        Confirm-Assignment $current $items
        $gateway = $items | Where-Object role -eq gateway
        $comfy = $items | Where-Object role -eq comfyui
        if ($Action -eq 'Stop') {
            if ($gateway.state -ne 'running' -or $comfy.state -ne 'running') {
                throw 'Check the interrupted worker locally before reconciling.'
            }
            # The VM closes admissions after confirming its own save boundary.
            $drain = @'
from pathlib import Path
closing = Path('/tmp/closing')
assigned = Path('/tmp/assigned')
if assigned.exists() and not closing.exists():
    raise SystemExit('Drain this assignment in Ubuntu before stopping it.')
was_closed = closing.exists()
closing.touch()
if int(Path('/tmp/active').read_text()) or (assigned.exists() and not was_closed):
    if not was_closed:
        closing.unlink()
    raise SystemExit('Wait for worker requests to finish and confirm the VM drain.')
'@
            Invoke-WorkerDocker exec $gateway.id python -c $drain
            $idle = 'import json,urllib.request as u; d=json.load(u.urlopen("http://127.0.0.1:8188/prompt",timeout=5)); exit(75 if d["exec_info"]["queue_remaining"] else 0)'
            Invoke-WorkerDocker exec $comfy.id python -c $idle
            Invoke-WorkerDocker stop --timeout 45 $gateway.id $comfy.id
        }
        $remaining = @(Get-WorkerContainers)
        Confirm-Assignment $current $remaining
        if (@($remaining | Where-Object state -ne 'exited').Count) {
            throw 'Shutdown not confirmed. The GPU remains reserved.'
        }
        Publish-WorkerStop $current
        return
    }
    if ($assigned -or (Test-Path -LiteralPath $release) -or $items.Count -or
        (Test-Path -LiteralPath (Join-Path $Root 'connector.pid'))) {
        throw 'Stop and reconcile the existing assignment first.'
    }
    $driver = Get-WorkerDevice
    $inputs = Get-WorkerInputs
    if ($Action -eq 'Prepare') {
        if (!$Model) { $Model = Join-Path $Root 'models/sd_turbo.safetensors' }
        $Model = (Resolve-Path -LiteralPath $Model).Path
        Confirm-WorkerAccess $Model
        if ($Model.StartsWith($repo, 'OrdinalIgnoreCase') -or $Model -match '(?i)[\\/]OneDrive[^\\/]*[\\/]' -or
            (Get-WorkerHash $Model) -cne $owner.model_sha256) { throw 'Use the pinned model in protected storage.' }
        if ($PreparedImage) {
            if ($Archive -or (Invoke-WorkerDocker image inspect $tag --format '{{.Id}}') -cne $PreparedImage) {
                throw 'Expected the approved prepared image digest.'
            }
        } elseif ($Archive) {
            if (!$Sha256 -or (Get-WorkerHash $Archive) -ne $Sha256) { throw 'CUDA archive checksum failed.' }
            Invoke-GuardedPreparation -DockerArguments @('load', '-i', (Resolve-Path -LiteralPath $Archive).Path)
        } else {
            if ((Get-PSDrive -Name C).Free -lt 40GB) { throw 'Allow 40 GiB for the CUDA build.' }
            Invoke-GuardedPreparation -DockerArguments @('build', '--build-arg', 'PROCESSOR=cuda', '--tag', $tag, $source)
        }
        $image = Invoke-WorkerDocker image inspect $tag --format '{{.Id}}'
        if ($image -cnotmatch '^sha256:[a-f0-9]{64}$') { throw 'Unverified CUDA image.' }
        Confirm-WorkerImage $image $inputs
        Save-WorkerRecord $prepared @{image=$image; model=$Model; inputs=$inputs}
        Write-Output "Prepared $image"
        return
    }
    $receipt = Get-Content -LiteralPath $prepared -Raw | ConvertFrom-Json
    Confirm-WorkerAccess $receipt.model
    if ($receipt.inputs -cne $inputs -or $receipt.image -cnotmatch '^sha256:[a-f0-9]{64}$' -or
        (Get-WorkerHash $receipt.model) -cne $owner.model_sha256 -or
        (Invoke-WorkerDocker image inspect $tag --format '{{.Id}}') -cne $receipt.image) {
        throw 'The prepared worker changed. Repeat Prepare.'
    }
    $run = [guid]::NewGuid().ToString('N')
    $env:LOCALAI_RUN = $run
    $env:LOCALAI_OWNER = $owner.installation
    $env:LOCALAI_DEVICE = $owner.device
    $env:LOCALAI_DRIVER = $driver
    $env:LOCALAI_IMAGE_ID = $receipt.image
    $env:LOCALAI_ROOT = $Root
    $env:LOCALAI_MODEL = $receipt.model
    $env:LOCALAI_START_MS = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $env:COMPOSE_DISABLE_ENV_FILE = '1'
    $compose = @('compose','-p','localai-win-images','-f',(New-WorkerRuntime $run $inputs))
    Invoke-WorkerDocker @compose config --quiet
    $current = @{owner=$owner.installation;device=$owner.device;run=$run;image=$receipt.image;phase='starting'}
    Save-WorkerRecord $record $current
    Invoke-WorkerDocker @compose up --pull never --no-build --force-recreate --wait --wait-timeout 480
    $started = @(Get-WorkerContainers)
    $current.items = $started
    $current.phase = 'started'
    Confirm-Assignment $current $started
    Save-WorkerRecord $record $current
    & (Join-Path $connector 'start.ps1') -Root $Root
    Write-Output "Windows image worker started. Verify run $run from Ubuntu before selecting it."
} finally {
    $guard.ReleaseMutex()
    $guard.Dispose()
}
