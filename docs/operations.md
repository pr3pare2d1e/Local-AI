# LocalAI operator guide

## Using the installed guest

If **LocalAI-Phase1** is running, go straight to the sites. If it is powered off, select only that VM in VirtualBox and use **Start → Headless Start**. Wait for Linux, Docker and the models to start. A cold boot on the reference Windows hypervisor can take several minutes. In Chrome on that PC, open [Open WebUI](http://ai.localhost) or [Operations](http://platform.localhost). Use `owner@localai.test` and the chat password for Open WebUI. Operations asks for the independent operator password. The port-80 mapping is for the deployment installation.

On the reference PC the protected lab folder is `%USERPROFILE%\LocalAI-Lab`. Keep this folder off OneDrive. From its root, use the Windows OpenSSH client to reach the Linux terminal. The pinned host key is in `host/known_hosts`. A changed key needs verification in VirtualBox before connecting. No Windows administrative shell is needed for service commands.

Open `host\access-deploy.json` privately in a text editor on the reference PC. The `chat` and `operator` values are separate passwords. Store them in your password manager. Keep them out of chats and uploads. Treat the file as sensitive even after changing the chat password in Open WebUI. The development and acceptance credential files belong to different installations.

```text
ssh -F NUL -o IdentitiesOnly=yes -o UserKnownHostsFile=host/known_hosts -o StrictHostKeyChecking=yes -i host/lab_ed25519 -p 22401 labowner@127.0.0.1
```

Run `cd "$HOME/src"` inside Linux, then `sudo ./scripts/check.sh`. The initial login material is separate from source. Keep the SSH key private. It grants administrative access to this guest. Never put the lab directory, access files or backup key in a knowledge base. The separate acceptance guest is disposable. Its test logins and chats do not belong to the deployment.

### Try the installed assistant

1. In [Operations](http://platform.localhost) choose **Run health check**. Wait for all seven services to pass. Leave the restart controls alone during an active job.
2. In [Open WebUI](http://ai.localhost) select **local-assistant**. Start a regular chat with **Web Search** and **Image** off. Try “Our imaginary orchard has a sign labelled LIME-431. Copy its label exactly, then list three fruit names on separate lines.” Open another chat, return to the first through the sidebar and ask “What was the label on the sign?” Look for `LIME-431` in the answer.
3. To test vision, attach the architecture diagram in a fresh chat. Keep **Image** off. Ask “Which component routes requests and what software is under Search?” Look for Traefik and SearXNG.
4. For a new picture, start another chat, turn **Image** on and try “Use generate_image once. Draw a small yellow sailboat on a blue lake in flat illustration style. Then give the illustration a one sentence caption.” Allow several minutes for the CPU worker. Look for both text and a picture in the reply.
5. Reopen that saved conversation, leave **Image** off and send “Make the sailboat red and write a short travel advert.” No upload is needed. The next reply should contain a new picture and the advert. Try “Give the original a green sail” to start again from the yellow boat.

The regular chats in this exercise are saved locally. See [knowledge, memory and web use](#knowledge-memory-and-web-use) for project folders, transcript references, editing and online search.

## Native Ubuntu migration candidate

Use a fresh Linux filesystem, the verified archive and native Docker Engine. For a local-only installation, run `sudo ./scripts/install.sh` on the guest. The default deploy, dev and restore ports are 18080, 18081 and 18082 respectively. Each mode uses a separate installation identity and volume. Both CPU roles work without a worker profile. Reach the two HTTP sites only on guest loopback. A different browser port, arbitrary bind address or extra published port is rejected. Keep remote access closed until the private HTTPS checks.

The existing VirtualBox guests still require their matching release and network. The legacy option requires the checked NAT guest. Never change the binding of an installed project in place. Restore to an unused target with its own identity instead. The following VirtualBox instructions apply to the previous release and recovery work.

## Windows host preflight

Run these checks before the [disposable lab](../tests/lab.md) and repeat them before the owner VM. Keep the originals off and retain the separate encrypted recovery package. The [Microsoft prerequisites](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/host-hardware-requirements) include hardware virtualization, SLAT and DEP. On this Windows 11 Pro workstation the running hypervisor hides individual CPU flags from `systeminfo`. Verify active virtualization-based security and a working WSL 2 kernel alongside the Windows feature inventory. An active hypervisor alone does not show that the full Hyper-V management stack is installed.

Keep [Docker Desktop on WSL 2](https://docs.docker.com/desktop/features/gpu/) for the Windows GPU. Keep the Ubuntu VM on its own native Docker Engine. Preserve existing page-file management, security settings, WSL distributions, Docker data and unrelated workloads. Do not recycle old VMs, prune the shared builder or count cached data as reclaimed space.

### Readiness

From the checkout in PowerShell 7, set `$lab` to a protected local Windows directory on the future VHDX drive. Run `./tests/integration/host-check.ps1 -Baseline -Directory $lab`. Record the returned UTC boot time. Baseline mode reports missing features and cannot certify a post-restart host.

If necessary, use an authorized Windows administrator session to enable the [Hyper-V role](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/install-hyper-v), services, PowerShell module and console. Keep the installation and reboot separate with [DISM's restart suppression](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/dism-global-options-for-command-line-syntax?view=windows-11). Check the servicing result first. If canceled, verify the actual feature state before trying again. Do not restart to complete a canceled installation.

Save open work, arrange a restart with the operator and allow Windows to finish servicing. Start the existing Docker Desktop backend after login. In a session with Hyper-V management access, run `./tests/integration/host-check.ps1 -Directory $lab -PreviousBootUtc $previousBoot` with the recorded pre-installation timestamp. Require a newer boot, active Hyper-V services, management access, preserved security, WSL 2, Docker Desktop Linux, Compose, the display driver and adequate headroom. A missing permission, pending feature or failed baseline stops new work. Do not change administrator group memberships or security controls to bypass a refusal.

### Capacity and stop criteria

These planning allowances are specific to the 32 GiB workstation and the current model set. Re-measure before each boot, build, large transfer and combined run. The Windows checks use MiB. Allow for allocations still to come when entering `-GrowthMiB` and `-WorkMiB`. Do not double count files already on disk.

| Resource | Initial allowance | When to pause |
| --- | --- | --- |
| Windows RAM and commit | Start with one 6 GiB guest. Budget 1 GiB startup overhead and keep another 4 GiB available in **both** counters. Allow additional measured worker or build demand separately. | Refuse boot below 11,264 MiB in either counter for this guest. Stop admitting new work if either falls below 4,096 MiB while running. |
| Guest CPU and memory | Start with four virtual CPUs, fixed 6 GiB RAM and 12 GiB of guest swap. Run heavy builds and measurements separately. | Pause on an OOM kill, sustained swap growth with stalls, heartbeat loss, or two consecutive failed dashboard checks. Record single provider failures even if they recover. |
| Windows disk | Allow 48 GiB initial growth for a dynamic 80 GiB VHDX including swap and native CPU builds, 3 GiB for installation media, 10 GiB for another protected copy and 12 GiB host reserve. The initial growth estimate is 62,464 MiB before reserve. | Check actual file growth and free space, including the Docker data drive. Do not consume the last 12 GiB. Require at least 29 GiB free in Ubuntu before a complete install. |
| Worker build and model delivery | Stress-test the budget with another 8 GiB RAM and commit, 40 GiB of temporary build storage and up to 14 GiB for a new local store and caches. Recalculate with actual reusable layers and verified copies before building. | Defer the combined run until measurements fit. Keep the VM off for large Windows-only builds. Recheck before adding each worker or another VM. |
| GPU | Sample whole-card memory, utilization and temperature on the RTX 3070 Ti. The text pair and image weights total 7,163,624,432 bytes on disk. Runtime use must be measured for each role and overlap. | Pause on allocation failure, unexpected CPU execution, device mismatch, lost job evidence or driver instability. Before a second role, budget its observed incremental peak plus 512 MiB for display variation. |

For the conservative combined estimate on a fresh target, use `-GrowthMiB 117760 -WorkMiB 8192`. These inputs include planned CPU disk growth. Reduce outstanding growth only after measuring material already safely accounted for. A negative result on this estimate is a planning warning. Record actual peaks and re-evaluate at the relevant task. Leave combined acceptance open until the physical trial passes. Never discard a pending save, release an uncertain reservation or kill unrelated workloads to make a check pass.

## Windows and VirtualBox

Keep this project in your Windows folder. Keep the VM, backups, keys and browser evidence on a private local disk outside OneDrive. Use a dedicated Ubuntu Server 24.04 LTS amd64 VirtualBox guest, an 80 GiB dynamically allocated disk and one NAT adapter. Verify your installer against Ubuntu’s SHA-256 list. Use an ordinary account with sudo.

The main VM has **8 GiB RAM and five virtual CPUs**. Four run the services and the fifth is kept free of normal service work. The separate acceptance VM used 6 GiB RAM and four vCPUs. Both have 12 GiB of Linux swap. This release targets CPU inference. Check CPU capabilities inside Linux with `lscpu`. Leave Windows security settings unchanged. See [Oracle's VirtualBox 7.0 performance notes](https://docs.oracle.com/en/virtualization/virtualbox/7.0/user/KnownIssues.html) for hosts using the Windows hypervisor.

Before a cold start, check **Task Manager → Performance → Memory**. Allow enough available physical RAM and room below the Windows commit limit for the guest and whatever else you want to run. If the PC is already busy, wait for capacity. The tested fallback is to shut down cleanly and reduce only the VM's base memory to 6,144 MiB. Leave the CPU layout and Linux swap unchanged. The lower allocation used more swap during image generation and made the chat site slower to respond during model loading. Restore 8,192 MiB while powered off once there is room.

Forward Windows TCP `127.0.0.1:80` to guest `10.0.2.15:18080`. Leave the host IP field explicitly set to loopback. Do not use bridged networking. Use the VirtualBox console or a temporary loopback-only SSH forward with a pinned host key and public key authentication. Check the Windows listener before enabling the gateway. The browser names are `ai.localhost` and `platform.localhost`.

For a fresh replica of the test environment, the lab used Ubuntu's [Noble server cloud image](https://cloud-images.ubuntu.com/releases/noble/release/), verified against `SHA256SUMS`. Clone its amd64 VMDK into a new 80 GiB dynamic VDI before first boot. Keep the verified base unchanged. Attach the VDI to SATA port 0. Use one Intel PRO/1000 MT Desktop NAT interface. The lab used a separate read-only NoCloud DVD labelled `CIDATA` on SATA port 1 with a unique instance ID, hostname and the operator's **public** SSH key. The key-only account `labowner` has sudo access. Root login, password authentication and SSH forwarding are disabled. The serial console output is private, and provides the host key for pinning. Wait for cloud-init to finish and detach the seed before attaching project media. Disable further cloud-init on this dedicated local guest with `sudo touch /etc/cloud/cloud-init.disabled` only once it has initialized correctly.

For repeated builds, make a separate copy of the verified base VMDK for each new guest. Check the copy's SHA-256 against the downloaded checksum before using VirtualBox's **Clone** action or `VBoxManage clonemedium disk <input.vmdk> <new.vdi> --format VDI --variant Standard`. Then resize the new VDI to 81920 MiB. Reopening the same cloud VMDK path for a second clone caused a VirtualBox media UUID conflict here. Leave the original guest disk, registered media and verified download intact.

The disposable acceptance guest uses `127.0.0.1:17480` to guest 18080, and `127.0.0.1:22402` to guest 22. Its deployment installer needs `--virtualbox --browser-port 17480`. Keep its known-hosts entry separate. On a constrained Windows PC, shut down the first guest cleanly before starting the second.

### Guest kernel and crash recovery

The acceptance guest experienced Linux kernel panics on Ubuntu virtual kernels 6.8.0-155 and 6.8.0-163. The revised setup uses 6.8.0-163 from Ubuntu's Noble updates and keeps the earlier kernel and initramfs in `/boot`. For another Noble cloud guest, review `apt-cache policy linux-virtual` and `sudo apt-get -s --only-upgrade --no-install-recommends --no-remove install linux-virtual`. On an existing installation, take and verify a backup before applying the reviewed upgrade. Keep the working kernel available through the GRUB advanced boot menu. After a cold start, check `uname -r` and `systemctl --failed`.

On the reference host, both failures occurred on entry to a virtual timer interrupt. The guest compatibility setting below disables [PCID](https://docs.kernel.org/6.8/admin-guide/kernel-parameters.html) in this VM. It can affect speed. We kept Windows, its security controls and the hypervisor unchanged. The underlying fault is unconfirmed. To reproduce the setting, use a new root-owned `/etc/default/grub.d/95-localai-vm.cfg` on this dedicated guest with the following contents.

```bash
GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT nopcid"
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=3
```

Run `sudo update-grub` and `sudo grub-script-check /boot/grub/grub.cfg`. After a normal cold start, confirm `nopcid` appears in `/proc/cmdline`. To revert, remove that option from the drop-in, validate the regenerated configuration and boot again. If boot fails, use the console's GRUB menu to edit the Linux line for one boot or select the previous kernel. The three-second menu is intentional.

These dedicated VirtualBox guests use `kernel.panic = 60` in `/etc/sysctl.d/90-localai-vm-recovery.conf`. This [Linux kernel setting](https://docs.kernel.org/admin-guide/sysctl/kernel.html#panic) requests a guest reboot 60 seconds after a fatal panic. It cannot prevent a panic or recover an unresponsive hypervisor. It is independent of the application installer. On a fresh dedicated replica with no conflicting policy, set that one line as root, apply it with `sudo sysctl -p /etc/sysctl.d/90-localai-vm-recovery.conf` and verify with `sysctl kernel.panic`. To return to the original halt behaviour, set the same value to zero in that file and apply it again.

If both sites stop responding, check the VM console and its private serial log. Allow time to boot and load the models. A slow chat, a missed SSH connection or a failed check alone is insufficient reason to power off. After an unplanned restart, check `sudo journalctl -k -b`, `systemctl --failed`, `sudo ./scripts/check.sh` from the working copy, then both logins, recent messages and uploads. If recovery repeats, preserve the logs and disk, stop the guest safely and review the kernel before resuming normal use.

After an unplanned guest restart, two Docker log streams could return an empty time window despite live traffic. Check `sudo journalctl -u docker -b` for decoder errors. Never treat missing records as proof of zero searches. Preserve the available evidence and verify an encrypted backup first. With the same trusted source and prepared images, use `sudo ./scripts/deploy-images.sh traefik open-webui` if those are the affected services. This interrupts chat and recreates both containers. Recheck health, saved content and fresh timestamped traffic. Leave the Docker storage files to Docker.

### CPU settings on the main VM

These settings apply only to the dedicated five-vCPU **LocalAI-Phase1** guest on the reference PC. We saw pauses during startup and inference with the original allocation. The main VM uses the default paravirtualization interface, a 100% CPU execution cap and the default process priority. Linux uses `kvm-clock`. The installation scripts do not change the VM, the kernel or Windows.

For a replica with the same symptoms, back up the installation first. Check for conflicting overrides in `/etc/default/grub.d` and `systemctl cat system.slice`. The following two root-owned files work together. Keep the earlier `95-localai-vm.cfg`. Confirm the guest has CPUs 0 through 4 before applying this layout.

In `/etc/default/grub.d/96-localai-timer-vcpu.cfg` use

```bash
GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT isolcpus=domain,4"
```

This keeps the scheduler from balancing ordinary work onto CPU 4 early in boot, including the period before the root filesystem mounts. The [kernel documentation](https://docs.kernel.org/6.8/admin-guide/kernel-parameters.html) recommends cpusets for general use. The boot option requires a reboot to undo. We also found that Docker could still assign container tasks to CPU 4.

On this dedicated guest Docker uses the systemd driver and cgroup v2. The [systemd CPU restriction](https://manpages.ubuntu.com/manpages/noble/man5/systemd.resource-control.5.html) applies to **all services in the guest's system slice**, including Docker. In `/etc/systemd/system/system.slice.d/95-localai-cpus.conf` use

```ini
[Slice]
AllowedCPUs=0-3
```

Run `sudo update-grub` and `sudo grub-script-check /boot/grub/grub.cfg`. Shut down cleanly, then start the VM from VirtualBox. Once the services are ready, check the output below. Expect `0-4` online, `4` isolated, `0-3` effective, `systemd 2`, and `0-3` for each of the seven container scopes.

```bash
cat /sys/devices/system/cpu/online /sys/devices/system/cpu/isolated
systemctl show system.slice -p EffectiveCPUs -p DropInPaths
sudo docker info --format '{{.CgroupDriver}} {{.CgroupVersion}}'
cat /sys/fs/cgroup/system.slice/docker-*.scope/cpuset.cpus.effective
cd "$HOME/src"
sudo ./scripts/check.sh
```

To revert this CPU change, rename just the two files above by appending `.disabled` to each filename. Regenerate and validate GRUB as above. Stop the VM cleanly. Set the old count of four CPUs while it is powered off and start it again. Check `/proc/cmdline`, `systemctl show system.slice -p AllowedCPUs` and the services. This rollback preserves the recovery menu, previous kernel and application data.

### Diagnosing a pause

A short text reply on this CPU can finish in seconds. A long follow-up can take two minutes. Reading the architecture diagram took about four minutes on the acceptance guest and nearly six minutes on the main guest under load. On the acceptance guest, generating a 512 × 512 image through chat took about six minutes and an edit about nine. A direct test of the image worker on the main VM took about three minutes, excluding chat and captioning. Times vary with the prompt and other activity on the PC. While waiting, avoid starting a duplicate job. Check the other site and look at recent activity before requesting a restart. Restarting a worker can interrupt its job.

If both sites and SSH stop responding together, check the guest console in VirtualBox and the VM log. The Windows host may still be responsive. During one early boot the console stayed at `Loading essential drivers` and the Linux watchdog reported a CPU stall. The virtual disk had finished its requests. Pausing and then resuming that VM in VirtualBox allowed startup to continue. A pause freezes all work in that VM. Reserve this step for a confirmed stall. Never discard a saved state or use Power Off as a routine restart.

After the guest responds, use the commands below from the installed Linux directory. Check the timestamps against Windows. Review `soft lockup`, `rcu` stall, disk, panic and out-of-memory events around the incident. A VirtualBox clock lag warning alone does not establish how long an application was unavailable.

```bash
date -u
uptime
timedatectl status
systemctl --failed
sudo journalctl -k -b --no-pager -p warning
sudo ./scripts/status.sh
sudo ./scripts/check.sh
```

If the clock jumps or stalls recur, keep the VM logs private, make a fresh encrypted backup when the services are healthy and use a clean guest shutdown. Keep Windows security settings in place. See the [test record](../CODEX.md) for results on this PC.

## Linux working copy

Use the source manifest and a temporary read-only VirtualBox shared folder or read-only ISO. Copy the verified source onto ext4. Unmount and detach the medium before running the installer. Never start Docker from the share. Use native [Docker Engine and the Compose plugin](https://docs.docker.com/engine/install/ubuntu/). A small guest needs swap for the CPU image workflow. Budget 12 GiB on the 80 GiB guest disk for swap if allocating less than 10 GiB RAM. Use `free -h`, `swapon --show` and `df -h /` to check before downloading models. Swap can keep a busy machine running, but it can substantially increase response times.

The source packager takes only UTF-8 LF files listed in `sources.list`. Review any additions before packaging. From the project root, run `python3 -I scripts/lib/source.py --pack /path/outside/checkout/source.tar`. Record its SHA-256 separately. On Windows the same script works with `python.exe`. Present that tar through a read-only share or as `source.tar` at the root of an ISO. On Linux, for a DVD attached as `/dev/sr0`, use these commands with the actual recorded hash.

```bash
sudo mkdir -p /mnt/localai
sudo mount -o ro,noexec,nodev,nosuid /dev/sr0 /mnt/localai
read -rp 'Source SHA-256: ' digest
echo "$digest  /mnt/localai/source.tar" | sha256sum --check - &&
  mkdir -p "$HOME/src" &&
  tar --no-same-owner --same-permissions -xf /mnt/localai/source.tar -C "$HOME/src" &&
  (cd "$HOME/src" && python3 -IB scripts/lib/source.py)
sudo umount /mnt/localai
```

Detach the DVD in VirtualBox. Use the same working path for subsequent releases. It must be an absolute Linux path without spaces. Transfer updates as the ordinary owner, verify the archive and re-run verification on the guest. The terminal operator is trusting the reviewed source on every install, build or deployment. Never run unreviewed code with sudo.

### Updating the installed working copy

Save or commit any work in progress on Windows first. From the Windows checkout, create the new source archive outside the project and note the printed digest. These commands assume the reference PC's folders and pinned SSH key. Use the lab folder as the working directory for the second command.

```text
python.exe -I scripts/lib/source.py --pack C:\Users\Micheal\LocalAI-Lab\media\candidate.tar
scp.exe -F NUL -o IdentitiesOnly=yes -o UserKnownHostsFile=host/known_hosts -o StrictHostKeyChecking=yes -i host/lab_ed25519 -P 22401 media/candidate.tar labowner@127.0.0.1:candidate.tar
```

Use a fresh staging directory inside Linux. Make a protected backup before changing the installed version. Finish any development work first because its source mounts track the working tree. The following keeps the old working copy, refuses a conflicting destination and updates the fixed path only after verification. Run it in a dedicated shell so an error stops the sequence.

```bash
(
  set -euo pipefail
  cd "$HOME"
  read -rp 'New archive SHA-256: ' digest
  [[ "$digest" =~ ^[a-f0-9]{64}$ ]]
  echo "$digest  candidate.tar" | sha256sum --check -
  staging=$(mktemp -d "$HOME/localai-candidate.XXXXXXXX")
  tar --no-same-owner --same-permissions -xf candidate.tar -C "$staging"
  (cd "$staging" && python3 -IB scripts/lib/source.py && sudo ./scripts/test/verify.sh)
  previous="$HOME/src.previous.$(date -u +%Y%m%dT%H%M%SZ)"
  [[ -d src && ! -L src && ! -e "$previous" ]]
  mv -T -- src "$previous"
  if ! mv -T -- "$staging" src; then
    mv -T -- "$previous" src
    exit 1
  fi
  printf 'Previous source retained in %s\n' "$previous"
)
```

Then use the commands below from `cd "$HOME/src"`. For a complete upgrade of a healthy installation, `sudo ./scripts/install.sh --yes` prepares the full set and reuses the existing settings. For an individual application change rebuild and deploy the selected services. Recheck health, sign-in and one saved chat. Before returning to prior images, verify that the database schema is compatible. Use the matching isolated restore for incompatible data.

## Setup

Install Docker Engine and Compose using the linked Ubuntu instructions, then install the guest utilities. Reserve at least 30 GiB of free guest storage before installation and leave space on Windows for the expanding disk and backups. The guest network needs internet for initial package, image and model downloads.

```bash
sudo apt-get update
sudo apt-get install -y bash curl openssl python3 jq age shellcheck iproute2 ca-certificates
sudo systemctl enable --now docker
cd "$HOME/src"
sudo docker run --rm hello-world
sudo ./scripts/test/verify.sh
sudo ./scripts/install.sh --virtualbox --browser-port 80
```

The installer defaults to deployment with all seven services. Without `--virtualbox` it binds guest loopback. The VirtualBox option checks the guest manufacturer, its single NAT interface and default route. Confirm the preview, choose independent printable passwords of at least 14 characters and at most 64 UTF-8 bytes, and keep them in your password manager. For an unattended first installation, `--credential-file /run/initial.json --yes` reads a root-only JSON object with string keys `chat` and `operator`. Remove that temporary file as soon as provisioning succeeds. Never put passwords into shell arguments, Git, Compose variables or the project directory.

- Open [chat](http://ai.localhost) and use `owner@localai.test` and the chat password. Open [operations](http://platform.localhost) with the separate operations password. Private HTTP is intended solely for this loopback setup. Do not forward to a LAN, public address, remote tunnel or other PC.
- Initial model downloads, CPU startup, document embedding and image jobs can take time. The browser gateway stays closed during first-time owner provisioning. The installer checks readiness before advertising URLs. If interrupted, re-run the same install command. Do not initialize an empty replacement when a required credential or volume is missing.
- A development installation uses `--mode dev` and port 18081 by default. To reach it on Windows, create a second NAT forward on `127.0.0.1:18081` to guest `10.0.2.15:18081` and include `--virtualbox`. Remove the temporary forward when done. Keep its browser profile separate, since browser cookies do not isolate by port.
- For a disposable subset use `sudo ./scripts/install.sh --mode dev --virtualbox --services traefik llama-cpp searxng`. Add the console with `sudo ./scripts/install.sh --mode dev --add backend frontend`. The same command can later add missing services by name. Only application source paths are mounted for development. Release images serve compiled assets from nginx.

## Daily use and updates

Run these from the verified working copy in Ubuntu. Add `--mode dev` or `--mode restore` for the other projects. The dashboard controls can recover individual application services when the runner is healthy. The guest terminal is independent of the dashboard.

```bash
sudo ./scripts/status.sh
sudo ./scripts/status.sh --json
sudo ./scripts/check.sh
sudo ./scripts/restart-images.sh llama-cpp
sudo ./scripts/rebuild-images.sh backend frontend
sudo ./scripts/deploy-images.sh backend frontend
```

Each image operation accepts one or more enabled service names or `all`. Omit the names in a terminal to enter them interactively. Rebuild prepares images and verifies weights. Deploy applies the prepared versions and current settings. Restart retains the existing container, image and settings. Deploy first when a container is missing. Exit 3 means a readiness check failed. Exit 75 means another action is running. Check status before retrying. Keep the operator-only log at `/var/lib/localai/<mode>/operation.log` private.

An unchanged install reuses verified local builds. A full install can also apply pending builds. The four project-built images use separate `:prepared`, `:current` and, after a replacement, `:previous` tags. This preserves inspection and history for the running and last replaced versions. The tags are local to each Compose project. Keep the verified release archive and a matching data backup for rollback. A Docker tag alone cannot restore the database.

The dashboard only restarts Open WebUI, llama.cpp, ComfyUI and SearXNG. A restart interrupts work on the selected service. The runner audit is in `/var/lib/localai/<mode>/audit/actions.db`. If operations are unavailable, check `sudo systemctl status localai-deploy-runner.service` and `sudo journalctl -u localai-deploy-runner.service`. After fixing a runner problem use `sudo systemctl restart localai-deploy-runner.service`. The operator session expires after one hour or an API restart.

To stop the guest, finish jobs and run `sudo systemctl poweroff` in Linux. Wait for VirtualBox to report Powered Off. Start the same guest headlessly from VirtualBox and allow Docker and systemd to recover the installation. Run `check.sh` again. Avoid forcibly powering off a writing guest. Never use a command that drops volumes or prunes unrelated resources.

## Knowledge, memory and web use

Select **local-assistant** in Open WebUI. The 2B model has an 8,192-token context window. The saved transcript remains in the database even when a long discussion no longer fits in a single model request. Put durable decisions in memory or attach a short source document. The chat attachment picker accepts up to 30 files and 25 MiB per file. Use a PDF with selectable text for document retrieval. Inspect the passages linked to the response when checking a fact.

- Keep each mirrored directory in its own knowledge base. In Open WebUI use Workspace → Knowledge, create a collection and upload the directory. Attach that collection to the matching chat folder. New project chats preload its accessible attachments. To refresh, select **Sync directory** and choose the same root again. Review removals before confirming. Sync may remove files absent from the selected tree. Use a backup before significant changes. Keep the original Windows directory as the source of truth.
- Store cross-project preferences in personal memory. Use folder memory and folder instructions for decisions that belong to one project. Review and remove entries that should no longer apply. Choose **Attachments → Reference Chats** for another transcript. A saved memory is available independently of the original transcript. For a decision that must stay inside a project, add it directly to that folder's memory. Attach a knowledge base separately to each folder that should use it. Creating a subfolder does not copy the parent's files.
- For a new personal preference use a fresh chat outside a folder, with memory enabled. Start a statement with “Please remember” followed by one fact. Confirm the actual entry in memory settings. The small model can make incorrect claims, including about saving a fact. Edit or delete entries manually. New conversations will use the revised list. Old chats, uploaded files and previous tool results can still contain the earlier wording.
- For a fact from an earlier message, ask “From this chat only, what did I say about the deadline?” or identify “my first message”. These English phrases and explicit references to a transcript omit automatic personal and folder recall for that request. They do not remove visible messages or explicitly attached sources. For a comparison that also needs memory, ask for the earlier message and your saved preference together. This small model can confuse similar subjects. Check important facts against the source message or attached document.
- Attach one local image with **Image** off to ask a visual question. Turn **Image** on for a new picture. Use a regular saved chat for edits across messages. Results are 512×512 and non-square inputs are centre cropped.
- In the same chat, use a direct English instruction such as “Make the dog black and write a short adoption pitch.” Clear edits work with **Image** off. A single current attachment takes priority. Otherwise the source is the latest generated image on the branch you are reading. Text replies between pictures do not change that choice. “Edit the first image” and “Give the original a blue collar” can select an earlier version. If several match, specify a picture by position and repeat the change. Older chats may lack the link to an original.
- Each successful edit saves another picture in Open WebUI. The worker receives a temporary input for processing. It does not need an earlier ComfyUI job, filename or URL. The current local installation can still keep working copies under its ComfyUI directory. This change does not delete them. Avoid removing files directly from Open WebUI storage.
- If the source is missing, choose another saved picture or attach a local one. If the image service fails, check **Operations**. Requested text appears under **Draft** when the text model is available. When completion is uncertain, check the conversation and worker before retrying. Repeating the request can start another job.
- For an opaque, flat graphic with one solid subject on a uniform background, put the colour change in a separate sentence, such as “Make the star orange.” Standard ComfyUI nodes mask the original foreground and guide the diffusion model.
- For a black coat on an animal described in the saved prompt as golden, tan or another warm colour, ComfyUI can darken warm areas before redrawing. The mask uses colour alone, so warm scenery can change too. Other edits use the regular image-to-image workflow. This small test model may change details or miss an instruction. Allow several minutes on the CPU before requesting another image.
- Web search starts off. Enable **Web Search** for the current chat and confirm before asking for online information. One approval can allow several queries and page reads. Bing and DuckDuckGo may receive the query. Public pages receive requests from your internet connection. Leave search disabled for private work. Web requests do not follow redirects. Use the final public URL directly when necessary. No external inference provider is configured.
- To ask explicitly for a search and a source, try “Search the web for Ubuntu Server documentation. Read the official documentation page and cite it as a clickable URL.” Check the linked page before relying on the answer. If the search tool reports an error, check SearXNG in Operations. External engines can also time out while the local service is healthy.

## Choosing processors

These commands belong to the Phase 2 candidate. Run them from the verified Ubuntu working copy after installing that release. The Phase 1 guest remains a CPU reference. Its Windows display adapter is outside the Ubuntu VM. Leave the owner deployment on the validated release while testing physical hardware.

### Start on CPU

On a native Ubuntu 24.04 x86-64 host install Docker Engine, Compose and the utilities in [Setup](#setup). Run `sudo ./scripts/test/verify.sh`, then `sudo ./scripts/install.sh` without VirtualBox options. The native default is guest loopback, with [chat](http://ai.localhost:18080) and [operations](http://platform.localhost:18080) on port 18080. Use a separate browser profile for each installation. Existing manifests without processor keys use local CPU. No NVIDIA packages, CUDA downloads or driver checks are needed for CPU inference.

Before a release upgrade, make a protected backup, retain the previous source archive and finish outstanding requests. Perform the [working copy update](#updating-the-installed-working-copy), run `sudo ./scripts/install.sh --yes` with the existing mode, then verify the mode, service count and a saved chat. A processor command requires the matching installed scripts, workflows and model configuration. It cannot be used to promote a different working copy.

```bash
cd "$HOME/src"
sudo ./scripts/check.sh
sudo ./scripts/maintenance/processor.sh list
sudo ./scripts/status.sh --json
```

Use the default `deploy` mode or insert `--mode dev` or `--mode restore` before the action. The inventory lists reservations across modes, physical UUIDs, driver versions and available telemetry. The operator dashboard shows the configured processor, verified execution, model and location. The GPU badge shows device memory, utilization and temperature when available. These are whole-card readings. A missing reading displays a dash. Use the terminal for the full UUID. Document embeddings run in Open WebUI on CPU.

### Prepare an NVIDIA host

Use a native Ubuntu machine with a supported driver. Follow the [NVIDIA Container Toolkit installation instructions](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) for Docker Engine. Coordinate any Docker restart with other workloads. Check `nvidia-smi` and `sudo docker info --format '{{json .Runtimes}}'`. The configured runtime list must include `nvidia`. Allow space for the separate CUDA images, build layers and downloads. Check `df -h /var/lib` and `sudo docker system df` first. A CUDA-enabled image alone cannot provide GPU access.

For a new CUDA image the installer checks free space on the Docker and containerd filesystems. Allow 12 GiB before pulling llama.cpp and 40 GiB before a fresh ComfyUI build. During image export the VM held the downloaded packages, build snapshot, compressed layers and another unpacked copy. Preparing an already verified image with matching inputs reuses it.

The [Docker device reservation](https://docs.docker.com/compose/how-tos/gpu-support/) uses one physical UUID for each role. Use the full value displayed by `list`, including `GPU-`. Indexes, shortened IDs, MIG IDs and lists are rejected. A parked installation retains its reservation. LocalAI cannot fence other applications that use the same hardware.

### Change a single role

Use `prepare` while the current release is healthy. This installs or verifies the selected image, model and optional gateway and leaves the active selection untouched. Keep the CPU image for offline recovery. Wait for chat replies, uploads, image jobs and downloads to complete before `set`. Avoid sending new requests or using the dashboard to restart services during a change.

```bash
# Set card1 to the full physical UUID reported by list.
read -r -p 'Chat GPU UUID > ' card1
sudo ./scripts/maintenance/processor.sh prepare llama-cpp cuda --device "$card1"
sudo ./scripts/maintenance/processor.sh set llama-cpp cuda --device "$card1"
sudo ./scripts/check.sh
```

This moves chat and vision together. The image role remains on its existing processor. For two separate cards, leave chat on its GPU and use a **different** UUID below. For a one-card handover, first run the following block and confirm that chat is on CPU and the old reservation is gone.

```bash
sudo ./scripts/maintenance/processor.sh prepare llama-cpp cpu
sudo ./scripts/maintenance/processor.sh set llama-cpp cpu
sudo ./scripts/check.sh
sudo ./scripts/maintenance/processor.sh list
```

```bash
read -r -p 'Available image GPU UUID > ' image_card
sudo ./scripts/maintenance/processor.sh prepare comfyui cuda --device "$image_card"
sudo ./scripts/maintenance/processor.sh set comfyui cuda --device "$image_card"
sudo ./scripts/check.sh
```

This covers both generation and editing. To return both roles to local CPU, use the commands below. Each `set` affects only the named provider and its private gateway. Confirm the first change before continuing.

```bash
sudo ./scripts/maintenance/processor.sh prepare llama-cpp cpu --location local
sudo ./scripts/maintenance/processor.sh set llama-cpp cpu --location local
sudo ./scripts/maintenance/processor.sh prepare comfyui cpu --location local
sudo ./scripts/maintenance/processor.sh set comfyui cpu --location local
sudo ./scripts/check.sh
```

### Use separate private workers

Omitting `--location` preserves the current location. `local` uses the main Compose project. `worker` uses a dedicated Compose project on the same engine, a private ingress and per-role mutual TLS. These examples work in a CPU-only lab. The CUDA form adds `--device` and replaces `cpu` with `cuda`.

```bash
sudo ./scripts/maintenance/processor.sh prepare llama-cpp cpu --location worker
sudo ./scripts/maintenance/processor.sh set llama-cpp cpu --location worker
sudo ./scripts/maintenance/processor.sh prepare comfyui cpu --location worker
sudo ./scripts/maintenance/processor.sh set comfyui cpu --location worker
sudo ./scripts/check.sh
```

Run lifecycle commands through the project scripts. A direct whole-project Compose start could create a duplicate provider. The worker gateways accept no public connections. Keep generated client material in the mode's `routes/clients/<role>` directory and server material in `workers/<role>/server`. They are outside the release and encrypted backup. The leaf certificates last 730 days. Check expiry with `sudo openssl x509 -noout -enddate -in /var/lib/localai/deploy/workers/llama-cpp/server/server.crt`. For renewal move the role to local mode, verify its worker has stopped, then move both matching credential directories to protected offline storage outside the routes directory. Selecting the private worker again provisions a new pair. Never mix keys between roles or modes.

Independent ComfyUI scratch storage is bounded and temporary. Input, output, temp, user and system temporary directories each have a 128 MiB limit. If a directory fills up, confirm all work has finished and the results have been saved in WebUI. Restarting that worker clears its input, temporary files, outputs and job history. The original local ComfyUI working directory is preserved across switches. Worker storage can use swap, so protect the host disk and swap. No external worker address or AWS processing is enabled.

### Handle an outage or interruption

- **Busy or unavailable** — Wait for in-flight work. Check the affected worker and private route. An inaccessible queue cannot prove that the worker is idle. If a process is hung, independently verify job state before an operator stops the exact affected container. A deliberate stop can discard an incomplete job. Wait for confirmation of shutdown before assigning a GPU elsewhere.
- **GPU missing, memory low or unexpected CPU execution** — Check `list`, the configured UUID and available VRAM. Fix the driver or card and restart that role, or explicitly select CPU using the commands above. An insufficient-memory check can rule out a configuration before switching. It cannot guarantee peak memory for every prompt. After a host service-manager reload, recheck both GPU roles because some NVIDIA runtime configurations can lose device access.
- **Switch failed** — The change attempts to restore the earlier selection. After interruption run `sudo ./scripts/maintenance/processor.sh recover` in the same mode from the matching working copy. Check `sudo ./scripts/check.sh`, the original saved conversation and the registry. Keep `processor-switch.json` and `gpu-claims.json` intact if recovery cannot confirm shutdown. Never delete an assignment to bypass a fault.
- **Return to CPU was interrupted** — If the previous GPU is unavailable and you had already requested a CPU switch, use `sudo ./scripts/maintenance/processor.sh recover --finish-cpu` in that mode. This completes the exact pending CPU selection. It checks the prepared CPU image and still requires confirmation of worker shutdown before releasing the GPU. The option is refused for a model change or a change to GPU.
- **After boot** — Check `sudo systemctl status localai-deploy-accelerators.service` and `sudo ./scripts/check.sh`. The startup unit runs once for commissioned GPU roles. A skipped unit on a CPU installation is expected. A valid interrupted switch leaves its own role for manual recovery. The unit can still start the other GPU after confirming its recorded identity. Manual recovery is required after a GPU runtime failure. CPU selection never happens automatically.
- **Lost image response** — Inspect the current conversation and the original worker. A timeout can follow a completed submission. Avoid resubmitting until the outcome is known. The app does not pool independent image workers.

## Private Docker workers

Start with [Docker setup and registration](../docker/README.md). Use this path for the new two-worker lab. The Operations login is unchanged. Each prepared role gets its own action once its profile is registered. Unprepared roles stay local. On native Ubuntu, register the version 2 role map with independent client identities after validating private access. Use the original tools only for the historical host-only profile. Review the current workload and target, confirm once and wait for the new health result. Monitor Windows separately. A dashboard health check, fallback or local restart never starts or restarts a Windows container.

Use the following commands in the installed Ubuntu working copy. Choose the revision for the specific role from the most recent choices output. Each switch invalidates old revisions. Replace the example destination with `cpu` for manual fallback even while Docker Desktop is stopped. Repeat for `llama-cpp` as needed. Both switches persist through a reboot.

```bash
sudo ./scripts/maintenance/processor.sh choices
read -rp 'Current revision for comfyui: ' revision
sudo ./scripts/maintenance/processor.sh select comfyui gpu --revision "$revision"
sudo ./scripts/check.sh
```

If a browser disconnects, reload Operations and check the history and current selection before taking another action. During a switch, a busy role, stale selection or unverified destination blocks the change. If a worker is unavailable, its last verified cache cannot prove that its current process has run a GPU request. An idle service can be ready with an unconfirmed processor until the next real job.

For an uncertain image, preserve the original worker and its temporary files. Use `sudo ./scripts/maintenance/processor.sh reconcile` against that same worker. The command can finish a known save or recover the exact bytes into protected guest storage. It cannot reconstruct lost work or reissue a prompt. If the original run is gone, preserve the journal and stop for operator investigation. For an interrupted selection, check `status.sh` and use `processor.sh recover`. The option `--finish-cpu` applies only to a previously requested GPU-to-CPU switch. Preserve newer writes.

Before full release updates, return both roles to local CPU while idle. Take a fresh encrypted backup, verify its off-guest copy and rehearse an isolated restore with the matching code and `--local-cpu`. Deployments with a private profile require new credential provisioning on a restored installation. The profile, keys, reservations, model caches and live run identities stay outside the backup.

To reverse the software upgrade, verify the new writes on CPU first. Confirm the older release supports the current database. Disable the new selector unit while idle with `sudo systemctl disable --now localai-deploy-selector.service`. Remove only the added network configuration, shut down cleanly and detach adapter 2. A disconnected cable still counts as an adapter. Restore the original release with the recorded volume identity and NAT settings and verify both sites and all seven services. Preserve the original parked restore.

## Windows image processing

**Legacy recovery only.** The following steps apply to the earlier connector. Skip this section for the two-worker Docker project.

This is a candidate for a VirtualBox installation with Windows Docker Desktop and WSL 2. It leaves text, vision, embeddings, chat, documents and saved images in Ubuntu. Only generation and edits use the selected image processor. A Windows image request sends its image inputs and the required workflow and prompt to the Windows PC. No cloud provider is involved. Keep the owner installation on its verified release until the [Windows checks](../tests/README.md) and recovery rehearsal pass.

### Initial pairing

Run `.\windows\verify.ps1` in PowerShell from the matching checkout. Allow 40 GiB of free space for a fresh CUDA build. Check Windows available memory, commit capacity, the backing volume, NVIDIA driver, available VRAM and VM heartbeat before starting. Stop testing on repeated timeouts, memory or disk exhaustion, a guest panic, a changed device or unexpected listeners. A CUDA device listing alone does not prove accelerated image generation.

Install and verify the candidate on CPU in an isolated installation first. Use the [private connection guide](windows-transport.md) to issue per-installation credentials, copy the verified SD-Turbo checkpoint to protected Windows storage, install the unprivileged relay and configure the single new loopback mapping. Raw ComfyUI stays unpublished. Never reuse test credentials for an owner deployment. Do not add any pairing directory, recovery key, backup, model or test profile to OneDrive, the source inventory, or an assistant knowledge collection.

For an offline build, use `Prepare` with `-Model`, `-Archive` and the trusted `-Sha256` digest. During a build or import the launcher samples Windows commit and free space on C. Below 1 GiB of available commit or 2 GiB of disk space it interrupts its own Docker command. These are emergency cutoffs. Allow substantially more headroom before starting. Sampling cannot prevent sudden exhaustion. If interrupted, let the host recover, check Docker Desktop locally and retain the verified input. No preparation receipt is issued for the interrupted command. Avoid simultaneous image work and large transfers during acceptance.

### Daily operation

Run the Windows commands in the checkout. Set `$root` to the original private pairing directory. Run Prepare only for a new or changed build. Start launches the GPU worker, gateway and restricted connector. A matching synthetic trial uses a different root.

```powershell
$root = "$HOME\LocalAI-Lab\images-deploy"
.\windows\worker\worker.ps1 -Root $root -Action Prepare
.\windows\worker\worker.ps1 -Root $root -Action Start
.\windows\worker\worker.ps1 -Root $root -Action Status
```

In the matching Ubuntu working copy, check both the prepared CPU path and the paired GPU. Select Windows only after preflight succeeds. Use the installation mode explicitly if it differs from `deploy`.

```bash
cd "$HOME/src"
processor=./scripts/maintenance/processor.sh
gpu=$(sudo python3 -IB -c 'import json; print(json.load(open("/var/lib/localai/deploy/windows/worker.json"))["device"])')
sudo "$processor" prepare comfyui cpu --location local
sudo "$processor" prepare comfyui cuda --location external --device "$gpu"
sudo "$processor" set comfyui cuda --location external --device "$gpu"
sudo ./scripts/check.sh
```

Check seven logical services in Operations. Image generation and editing should show Windows and GPU. Unsupported utilization or temperature appears as a dash. A missing, stale or mismatched worker degrades images. Windows restart controls are absent. The trusted guest rejects a Windows restart even with an earlier confirmation. Local restart options still require the independent Operations login and confirmation.

### Manual CPU recovery and clean shutdown

When no transfer or save is outstanding, run these Ubuntu commands even with the connector down. A local CPU selection persists after reconnecting.

```bash
sudo ./scripts/maintenance/processor.sh set comfyui cpu --location local
sudo ./scripts/check.sh
sudo ./scripts/maintenance/processor.sh list
```

If an image outcome is uncertain, keep the same Windows run and restore its connection. Use `sudo ./scripts/maintenance/processor.sh reconcile`. A confirmed output that could not be saved into Open WebUI may be downloaded into the private `/var/lib/localai/deploy/recovered-images/` directory. Review it locally. This procedure never rewrites a conversation. Preserve any recovered file separately before retiring the installation. If evidence is missing, leave the request unresolved. Do not clear the pending file, resubmit the job or stop its original worker.

An offline CPU switch leaves **Windows GPU release pending**. For a planned shutdown return to CPU, then run `sudo ./scripts/maintenance/processor.sh drain` while the same Windows run is reachable. On Windows run `.\windows\worker\worker.ps1 -Root $root -Action Stop`. A lost delivery acknowledgement or a verified abrupt shutdown uses `-Action Reconcile` on Windows. The [shutdown procedure](windows-transport.md#reconnect-or-return-to-cpu) distinguishes delivery from verification. Finish in Ubuntu with `sudo ./scripts/maintenance/processor.sh release` and check `list`. A timeout never releases the card.

After an interrupted processor change use `sudo ./scripts/maintenance/processor.sh recover` to restore the original verified route. When the interrupted change was an explicit GPU to CPU request, `recover --finish-cpu` can complete it without the Windows worker. Preserve the journal and claims if verification fails. Recheck a saved conversation, image generation and editing, both websites and seven logical services before resuming use.

### Data protection

Use the [backup procedure](#backups-and-an-isolated-restore) with no outstanding image request. Windows stays under local control. An idle unreachable worker can leave image health degraded after a successful backup. Verify the archive checksum independently. The archive includes software, processor settings and VM data. Live run claims, pairing keys, scratch images, standalone recovered images, connector state and weights are excluded. A worker restore requires `--local-cpu` into an unused target with matching trusted code. Check the data fingerprints before new work and create fresh credentials for any subsequent pairing. Keep the original encrypted archive and recovery identity in separate protected locations.

## Model replacement

Open WebUI keeps one model named `local-assistant` in its connection settings even during outages. Seeing it in the selector tells you which model is configured. Use Operations or `sudo ./scripts/check.sh` for live availability. If the model is unavailable, recover llama.cpp, wait for readiness and retry the failed turn. Saved conversations remain available while the worker is down.

New installations use Qwen3.5 2B with its matching projector. The internal manifest calls this pair `alternative`. The smaller 0.8B pair misread a product name in the test diagram. Use `sudo ./scripts/maintenance/model.sh text` to try it, then `sudo ./scripts/maintenance/model.sh alternative` to go back to 2B. Existing installations keep their chosen model. Both pairs use the same alias and leave the embedding model and WebUI database in place. The command keeps the current processor and worker location. It checks the installation, verifies both model pairs and drains the chat worker before replacing it. If interrupted, use the same `processor.sh recover` procedure as for a processor change. Test with real images and tools after switching. Make a protected backup before upgrading an application that can migrate data.

## Backups and an isolated restore

Backups retain the model and processor metadata for auditing. GPU reservations, private worker credentials and scratch storage stay on the original host. When the archive specifies CUDA or separate workers, add `--local-cpu` to the restore command below to explicitly accept local CPU operation. A restore without this acknowledgement stops before creating the destination. Verify the restored data and then prepare and select any desired workers separately. Restore a prior Phase 1 archive with its matching release before upgrading it.

Prepare a dedicated age identity and keep the **private key** off the VM and separate from the archive. With age installed on a trusted machine, `age-keygen -o backup-key` generates an identity and `age-keygen -y backup-key > backup-recipient` writes the public recipient. Copy only the recipient to the Linux account. Anyone with both the identity and the archive can recover the owner’s private data.

On the reference installation, `$HOME/backup-recipient` in Ubuntu holds the supplied public recipient. The matching identity is in the protected Windows lab under `host\backup-key`. Keep a separate secure copy of that private key before relying on backups. Losing the PC can also lose every copy held on it. For a new recipient, keep the old identity for any earlier backups. The development archive created during testing holds synthetic examples only.

Run the following when no jobs are in progress. The command closes the browser routes, stops the runner and the chat and image writers, checks the database, encrypts the volume and application state, and starts the services again. Chat attachments, saved images, the local database, index, account and runner credentials, audit record, configuration and source snapshot are included. Downloadable weights, rebuildable model caches and temporary ComfyUI input/output are separate. Retain the pinned model manifest and trusted source archive.

```bash
cd "$HOME/src"
sudo ./scripts/maintenance/backup.sh --recipient "$(cat "$HOME/backup-recipient")"
sudo ./scripts/check.sh
```

Copy the resulting `.tar.gz.age` and `.sha256` from `/var/lib/localai/backups/` to protected local storage **outside** the VM and OneDrive. Keep a separate trusted record of the printed digest. Verify the exported bytes. A backup on the VM alone cannot recover from losing the virtual disk.

The backup directory is root-only. To export from the reference guest, stage just the encrypted archive and checksum for the SSH account. Enter the exact filename printed by the deployment backup, excluding its directory.

```bash
(
  set -euo pipefail
  read -rp 'Encrypted archive filename: ' name
  [[ "$name" =~ ^localai-deploy-[0-9]{8}T[0-9]{6}Z\.tar\.gz\.age$ ]]
  stage=$(mktemp -d "$HOME/localai-export.XXXXXXXX")
  for suffix in "" .sha256; do
    sudo install -m 600 -o "$(id -un)" -g "$(id -gn)" \
      "/var/lib/localai/backups/$name$suffix" "$stage/$name$suffix"
  done
  (cd "$stage" && sha256sum --check "$name.sha256")
  printf 'Export folder %s\n' "${stage##*/}"
)
```

From the protected Windows lab folder, replace `localai-export.XXXXXXXX` with that export folder and `ARCHIVE` with the encrypted filename. Use a new destination for each export. Compare the SHA-256 output with the digest you recorded at backup time.

```text
scp.exe -r -F NUL -o IdentitiesOnly=yes -o UserKnownHostsFile=host/known_hosts -o StrictHostKeyChecking=yes -i host/lab_ed25519 -P 22401 labowner@127.0.0.1:localai-export.XXXXXXXX backups/
certutil.exe -hashfile backups\localai-export.XXXXXXXX\ARCHIVE SHA256
```

To rehearse recovery, provide another loopback-only mapping on port 18082 and use the matching trusted source release. Place the encrypted file under `/var/lib/localai/backups/` as root with mode 0600. Put the identity temporarily at `/run/restore-key` with root ownership and mode 0600. Ensure sufficient disk for temporary extraction and a new copy of the volume. The default restore mode creates a separate installation with its own project name, volume, secrets directory and service unit. It refuses an existing target.

The reference guest already contains stopped development and restore projects from the drills. Keep these stopped. Only `localai-deploy` should run there. For the next rehearsal use a fresh guest with an unused restore target, the same approved source and enough space. Keep any existing owner disk intact.

```bash
(
  set -euo pipefail
  cd "$HOME/src"
  sudo test -f /run/restore-key
  trap 'sudo unlink /run/restore-key' EXIT
  read -rp 'Trusted archive SHA-256: ' digest
  read -rp 'Absolute path to the encrypted backup: ' archive
  sudo ./scripts/maintenance/restore.sh --virtualbox --browser-port 18082 \
    --archive "$archive" --sha256 "$digest" --identity /run/restore-key
  sudo ./scripts/check.sh --mode restore
)
```

Remove the temporary key even if the restore fails. In a **fresh browser profile**, sign in at `http://ai.localhost:18082` and `http://platform.localhost:18082` with the backed-up accounts. Verify one known chat, the bytes of a saved file and image, a memory and a document citation. Check the original installation separately. For a fresh replacement VM only, use `--mode deploy --browser-port 80` with the production mapping and no existing deployment. Avoid trying old application images against a migrated database. Keep the original disk intact and restore the matching archive in isolation first.

If a migration, credential, model or volume check fails, leave the impacted installation closed. Inspect the private operation log, compare the recorded image digests and recover from a known compatible release. Do not create a replacement secret or blank volume against an existing installation. Project controls never run a global Docker cleanup.
