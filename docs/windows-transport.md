# Private Windows image connection

Use this procedure with matching, reviewed Windows and Ubuntu sources. The examples target the deployment installation on **LocalAI-Phase1**. For a trial, use a dedicated installation, pairing directory and VM mapping. Only one pairing can use these relay ports at a time. Keep image processing on CPU until Windows preparation and the connection checks succeed. See the [operator guide](operations.md) for backups, installation and processor recovery.

## Connection boundaries

| Endpoint | Use |
|---|---|
| Windows `127.0.0.1:22431` → guest `10.0.2.15:22431` | VirtualBox NAT for Windows-initiated TLS 1.3 connections to the unprivileged Ubuntu relay |
| Guest image bridge gateway, port `22432` | Traefik and Ubuntu operator checks establish a second, end-to-end mutual TLS connection through the relay |
| Windows `127.0.0.1:22433` | The paired gateway terminates the inner TLS connection for the image API |

Keep the VM on NAT. Leave guest access to Windows loopback disabled. Keep the original browser and SSH mappings. Never open a LAN firewall port, publish ComfyUI itself, expose a Docker socket or enable an SSH forwarding account. The connector supports only the fixed gateway destination and delivery of shutdown records. There is no Windows restart or command API.

The connector runs under a restricted Windows token. It stages Python in the pairing directory, reads the connector credentials and outbox, and writes acknowledgements. Startup checks for a restricted token and rejects readable gateway or signing keys and accessible Docker pipes. The relay uses a systemd dynamic user with separate credentials. It cannot decrypt the inner TLS connection. The relay and the gateway have independent trust roots.

## Prepare the connection once

1. Install the matching release in Ubuntu and verify CPU processing first. Use PowerShell 7.2 or newer, the normal Windows CPython installation with `python.exe`, its standard library and TLS 1.3, and one NVIDIA device visible to `nvidia-smi.exe`. Use Docker Desktop with the WSL 2 Linux engine for the worker. Keep models and keys in protected local storage outside the checkout, synced folders and knowledge collections.

2. Check the existing rules from Windows. If that exact loopback mapping exists, reuse it. Stop if another rule or listener occupies the port. For a running VM without the rule, issue the last command once.

   ```powershell
   $vbox = "$env:ProgramFiles\Oracle\VirtualBox\VBoxManage.exe"
   $vm = 'LocalAI-Phase1'
   $rule = 'localai-images,tcp,127.0.0.1,22431,10.0.2.15,22431'
   & $vbox showvminfo $vm --machinereadable | Select-String 'Forwarding'
   & $vbox controlvm $vm natpf1 $rule
   ```

   Recheck after a cold start. For a persistent rule, use `& $vbox modifyvm $vm "--nat-pf1=$rule"` while powered off if it is absent. Keep the exact rule name for retirement.

3. From the Windows checkout, create a **new** protected directory. Record this location and reuse it for worker management. Skip this step on a paired installation.

   ```powershell
   $root = "$HOME\LocalAI-Lab\images-deploy"
   .\windows\pairing.ps1 -Action Request -Root $root
   ```

   Transfer only `$root\request.json` to the Ubuntu administrator's home directory using the existing SSH connection with its verified host key. Verify the expected device and request. Do not transfer either side's private keys. In Ubuntu run the following with the trusted release.

   ```bash
   state=/var/lib/localai/deploy
   umask 077
   sudo python3 -IB "$state/release/scripts/lib/pairing.py" --mode deploy \
       < "$HOME/request.json" > "$HOME/response.json"
   ```

   Return only the successful `response.json` over that same trusted channel to `$root\response.json`. Accept it on Windows.

   ```powershell
   .\windows\pairing.ps1 -Action Accept -Root $root -Response "$root\response.json"
   ```

4. Resolve the current internal image network with the verified Ubuntu working copy. Install the relay from the trusted release. This starts or restarts only the relay. Run it when image requests are idle.

   ```bash
   cd "$HOME/src"
   state=/var/lib/localai/deploy
   bridge=$(sudo ./scripts/maintenance/processor.sh bridge) &&
       sudo "$state/release/scripts/relay/install.sh" "$state/windows/relay" "$bridge"
   sudo systemctl is-active localai-image-relay.service
   sudo ss -lnt '( sport = :22431 or sport = :22432 )'
   ```

   Expect the guest NAT IP on port 22431 and exactly the selected bridge gateway on 22432. The installer requires root-owned private relay keys and an active Docker bridge. If the image network is recreated with a new gateway, repeat this step before resuming image work.

## Start and check

Place the pinned SD-Turbo model in `$root\models\sd_turbo.safetensors` before preparation. The Windows launcher checks the pinned digest. From the Windows checkout run `Prepare` once for a matching build, then `Start` when needed. The launcher starts the restricted connector automatically.

```powershell
.\windows\worker\worker.ps1 -Root $root -Action Prepare
.\windows\worker\worker.ps1 -Root $root -Action Start
.\windows\worker\worker.ps1 -Root $root -Action Status
Get-NetTCPConnection -State Listen -LocalPort 22431,22433 | Select-Object LocalAddress,LocalPort
(Get-Content "$root\worker.json" -Raw | ConvertFrom-Json).device
```

Both Windows listeners must be loopback only. Use the full device UUID from the last command in Ubuntu. Verify that CPU recovery is prepared, then check the external worker before switching. Wait for all image requests to finish.

```bash
cd "$HOME/src"
gpu='GPU-replace-with-the-full-uuid'
sudo ./scripts/maintenance/processor.sh prepare comfyui cpu --location local
sudo ./scripts/maintenance/processor.sh prepare comfyui cuda --location external --device "$gpu"
sudo ./scripts/maintenance/processor.sh set comfyui cuda --location external --device "$gpu"
sudo ./scripts/check.sh
```

Stop on any failed step. Check the image processor, device and verified health in Operations. Only the Windows operator controls worker lifecycle. Linux checks readiness, pairing, device, run and model contract. A listening socket or running connector alone proves none of those.

## Reconnect or return to CPU

The connector maintains up to eight concurrent image connections. It renews unused streams and retries failed connections after about two seconds. An active request interrupted by a disconnect is never automatically replayed. Check the Windows worker status, loopback listeners, VM mapping, systemd service, current bridge and certificate expiration. Check `sudo journalctl -u localai-image-relay.service` privately. Restore connectivity to the same worker, then use `sudo ./scripts/maintenance/processor.sh reconcile` for uncertain jobs before retrying.

If the connector process exited and left a stale marker, confirm the worker identity and absence of active requests first. For connector-only recovery on Windows use the following commands. The stop script checks PID, creation time and executable location before terminating a matching process. It leaves the worker and its assignment untouched.

```powershell
.\windows\connector\stop.ps1 -Root $root
.\windows\connector\start.ps1 -Root $root
```

When the worker is offline, the operator can still explicitly select prepared CPU processing if the local admission gate is idle. A pending image record blocks switching until the original worker has reconciled the request. The GPU reservation remains until a signed shutdown is verified.

```bash
sudo ./scripts/maintenance/processor.sh set comfyui cpu --location local
sudo ./scripts/check.sh
```

For a planned shutdown, finish image work and switch to CPU first. In Ubuntu run `sudo ./scripts/maintenance/processor.sh drain` to confirm the Windows worker is idle. After an offline CPU switch, reconnect to the same Windows run for this check. Then use `.\windows\worker\worker.ps1 -Root $root -Action Stop`. If delivery was interrupted after shutdown, restore connectivity and run `.\windows\worker\worker.ps1 -Root $root -Action Reconcile`. In Ubuntu run `sudo ./scripts/maintenance/processor.sh release` and `sudo ./scripts/maintenance/processor.sh list`. Verify the previous reservation has cleared before reassigning the GPU.

The launcher signs a stop record for the specific installation, mode, role, device and run. The connector delivers the bytes from `outbox\release.json`. A matching `acks\release-<sha256>.ack` confirms durable storage under `/var/lib/localai-image-relay/release-<sha256>.json`. Ubuntu separately verifies the digest, signed contents and active reservation. Preserve the outbox, receipts and ownership records on any mismatch. Never delete an assignment to bypass a fault.

## Retire the connection

The paired leaf certificates last 365 days. Check in advance with `sudo openssl x509 -in /var/lib/localai/deploy/windows/relay/server.crt -noout -enddate`. For retirement or rotation, first confirm CPU operation, Windows worker shutdown and release of the reservation. Then disable the Ubuntu relay and retire the pairing in order.

```bash
state=/var/lib/localai/deploy
sudo "$state/release/scripts/relay/install.sh" "$state/windows/relay" --retire &&
    sudo python3 -IB "$state/release/scripts/lib/pairing.py" --mode deploy --retire
```

The first command removes the matching service unit. The second moves the guest keys and pairing records to a root-only `$state/retired-windows-*` directory outside live trust paths and backups. Preserve that directory, the retired Windows pairing directory and the relay receipts. For rotation, repeat pairing with a fresh Windows directory and reinstall the relay.

When retiring permanently, verify the NAT rule again. For a running VM remove only the matching rule by its actual name, for example `& $vbox controlvm $vm natpf1 delete localai-images`. For a powered-off VM use `& $vbox modifyvm $vm "--nat-pf1=delete=localai-images"`. Recheck the original browser and administration mappings.
