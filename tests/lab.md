# Registering a disposable lab

Use this procedure only on a new synthetic test machine. Keep the owner and earlier recovery guests unregistered. The [task list](../tasks.md#2-build-the-hyper-v-lab) controls installation, enrollment and acceptance. The [guest check](integration/lab.py) and [Windows check](integration/lab-readiness.ps1) read the registration. Neither can create or repair it.

## Machine

Generate a random 32-character lower-case hex lab ID once for the trial. Use its first 12 characters as `SHORT`. Set the Generation 2 VM name to `LocalAI-Lab-SHORT`, the Ubuntu hostname to `localai-lab-SHORT` and the guest admin account to `labowner`. Use one dedicated VHDX named after the VM in the private Windows lab directory, one internal NAT switch, Linux Secure Boot and no snapshots during measurements. Verify that unrelated disks and network adapters are absent. Use separate lab IDs for independent installations on different VMs.

On Windows read the VM's `Id`, the [VHDX](https://learn.microsoft.com/en-us/powershell/module/hyper-v/get-vhd) `DiskIdentifier` and the [adapter](https://learn.microsoft.com/en-us/powershell/module/hyper-v/get-vmnetworkadapter) `SwitchId` independently. Check the VHDX path and switch type. Record the identifiers as canonical lower-case GUIDs. The example is synthetic. Replace every value except `purpose`. Store `machine.json` in the lab directory outside the checkout and synced storage. Limit access to the operator and SYSTEM.

```json
{
  "purpose": "localai-disposable-lab-v1",
  "lab_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "vm_id": "11111111-1111-1111-1111-111111111111",
  "disk_id": "22222222-2222-2222-2222-222222222222",
  "switch_id": "33333333-3333-3333-3333-333333333333"
}
```

Run `./tests/integration/lab-readiness.ps1 -Lab $lab -Phase before-boot` before boot. This checks registered offline hardware and the [startup reserve](../docs/operations.md#capacity-and-stop-criteria). Budget peak workload and recovery storage separately. Keep the physical devices, CPU reference and old recovery image outside the experiment.

At the guest console verify the hostname, `/sys/class/dmi/id/product_uuid`, SSH host-key fingerprint, address and route. Record the firmware UUID independently from the Windows VM ID. Put the SSH private key in `identity` on Windows, the verified public host key under the alias `localai-lab-SHORT` in `known_hosts` and the current private IPv4 address in `guest-ip.txt` in the lab directory. The Windows check uses key-only SSH with forwarding disabled and noninteractive sudo to run only the release's verification entry point. Keep private keys off the guest. On Ubuntu create `/etc/localai-lab` owned by root with mode 0700. Install the verified machine record there as root with mode 0600.

## Installation

After installing a mode, check the trusted manifest against the independently reviewed package and inspect that mode's `installation.json` and `applied.json`. Check the volume's Docker labels and `.installation` marker. Create a matching `deploy.json`, `dev.json` or `restore.json` in both registered directories. Use root ownership and mode 0600 on Ubuntu. Use exactly these fields.

| Field | Source |
| --- | --- |
| `machine` | The complete machine object above. |
| `mode` and `bios_uuid` | Exact mode and guest console firmware UUID. |
| `installation` | The 24-character installation ID in the mode manifest. |
| `release` | SHA-256 of the trusted `SOURCE.sha256` file, matching the reviewed package and applied release. |
| `volume` | Full `localai-MODE-webui-INSTALLATION` name. Only a partial dev mode without WebUI permits JSON null. |
| `port` | Numeric guest loopback port. The browser and guest ports must match. |
| `ai` and `platform` | Exact `chatOrigin` and `operationsOrigin` strings without paths. |

Use `http://ai.localhost:PORT` and `http://platform.localhost:PORT` only inside the guest. After private access approval, the lab names are `https://la-SHORT-MODE-chat.TAILNET.ts.net` and `https://la-SHORT-MODE-ops.TAILNET.ts.net`. Replace the capitalized fields. Recheck the registration after a deliberate deployment or origin change. Do not copy the registration into a backup, an owner installation or another VM.

From the verified Ubuntu working directory run `sudo python3 -IB tests/integration/lab.py check deploy`. Substitute the intended mode. Repeat on Windows with `./tests/integration/lab-readiness.ps1 -Lab $lab -Mode deploy -Phase running`. Windows compares both records over the pinned connection and requires a healthy VM heartbeat. A stale digest, unexpected hostname, wrong VM, modified release, volume mismatch or unregistered origin stops the test. Investigate mismatches before replacing any evidence.

## Browser and measurement

Use a private copy of the `tests` directory with `integration`, `fixtures` and `e2e` together, or the verified checkout with an external Playwright installation. Set `LOCALAI_LAB` to the absolute path of the private lab directory and `LOCALAI_MODE` to the exact registered mode. Follow the [browser procedure](README.md#environment). On Windows the harness requires private HTTPS and a live VM check before loading credentials. A guest-side browser can use verified local HTTP when its operator can run the read-only lab check with sudo. Use a separate, access-controlled copy of the registration for the unprivileged browser. Never run the browser as root.

The [Windows sampler](integration/windows-resources.ps1) checks hardware and thresholds during the trial and rechecks the guest at the end. It cannot stop a workload. Pause on any failure. Keep one lab digest per benchmark and per browser timing comparison. A digest changes with the VM, installation, release, volume or origin pair. Repeat benchmarks after a change. Use `-Phase private-network -Profile <absolute-profile>` for local gateway checks only after M16. Verify the effective grants and denied traffic separately.
