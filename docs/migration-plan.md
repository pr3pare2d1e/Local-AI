# LocalAI migration plan

**Decision · 28 December 2026** — Develop on Windows, run LocalAI in Ubuntu Server 24.04 on Hyper-V and use the desktop RTX 3070 Ti through one reusable GPU worker implementation. Move the application to the spare Ubuntu laptop after development. The [task list](../tasks.md#localai-migration-tasks) controls the order of work.

**AWS stays out of this migration.** Complete cleanup, move the owner installation to Hyper-V, verify private Tailscale access and prove both GPU roles on Windows first. The last local task, M36, records the decision to close this phase. Cloud work needs its own scope after that decision.

## What changes and when

| Order | Work | Evidence needed to continue |
| --- | --- | --- |
| 0 · [M01–M03](../tasks.md#0-protect-the-current-installation) | Protect the existing CPU release and establish a baseline. | Known owner and lab identities, usable recovery material and a reproducible test baseline. |
| 1 · [M04–M08](../tasks.md#1-clean-up-the-source) | Consolidate shared code and isolate VirtualBox assumptions. | The portable path works with synthetic peers. The earlier release remains recoverable. |
| 2 · [M09–M12](../tasks.md#2-build-the-hyper-v-lab) | Build a fresh Hyper-V lab and prove CPU operation. | Clean Linux installation, seven services, successful cold boot and recovery without GPU workers. |
| 3 · [M13–M18](../tasks.md#3-restrict-access-with-tailscale) | Add private HTTPS sites and private worker connections. | Permitted devices succeed, forbidden paths fail and local recovery works with Tailscale down. |
| 4 · [M19–M24](../tasks.md#4-prove-the-reusable-worker-on-windows) | Run both roles on the Windows GPU through Ubuntu. | Verified saves, concurrent CUDA work, independent switching and safe interruption handling. |
| 5 · [M25–M30](../tasks.md#5-retire-old-code-and-qualify-the-release) | Retire the old transport and qualify the cleaned build. | Full regression suite, three timing wins, fresh install, upgrade, restore and reversal on the final package. |
| 6 · [M31–M36](../tasks.md#6-move-the-owner-installation-and-close-the-phase) | Move the owner once and prove the result. | One writable installation, verified data, private access, GPU and offline CPU recovery, documented rollback. |

## Target before AWS

```mermaid
flowchart TB
    User["Owner devices"] --> Chat["Private chat HTTPS"]
    Admin["Admin device"] --> Ops["Private Operations HTTPS"]
    subgraph VM["Hyper-V · Ubuntu Server"]
      Chat --> Web["Traefik · chat listener"] --> UI["Open WebUI"]
      Ops --> Control["Traefik · Operations listener"] --> API["Dashboard and Fastify"]
      UI --> Data[("Chats, files, saved images, memory and index")]
      UI --> Route["Traefik · internal providers"]
      Route --> CPU["CPU text and image engines"]
      Route --> Search["SearXNG"]
      API --> Runner["Restricted recovery runner"]
      API --> Selector["Processor selector"]
      Selector -. changes one route .-> Route
    end
    subgraph PC["Windows · Docker Desktop with WSL 2"]
      Text["Text gateway and llama.cpp"] --> Card["RTX 3070 Ti"]
      Images["Image gateway and ComfyUI"] --> Card
      Store["Local model store"] --> Load["Verified per-role caches"]
      Load --> Text
      Load --> Images
    end
    Route -->|Tailscale and mutual TLS| Text
    Route -->|Tailscale and mutual TLS| Images
```

The diagram shows alternative destinations. Each request uses one selected destination for its role. Ubuntu owns the application and durable data. Windows owns the source checkout and GPU processes. Closing Docker Desktop must leave both local CPU choices usable. The VM still depends on Windows power, memory and uptime until the laptop move.

### One worker implementation, two roles

Build from [docker/gpu](../docker/gpu/README.md). Share packaging, authentication, health reporting, model checks, request tracking and GPU evidence across hosts. Run separate role instances. The text role serves chat and vision through llama.cpp. The image role runs ComfyUI generation, editing and masks. Keep their different protocols, image builds, permissions and caches. The same role package must be deployable independently on another Linux Docker host.

| Decision | Where it belongs |
| --- | --- |
| Installation mode | Ubuntu selects `dev`, `deploy` or an isolated `restore`. None implies a particular hypervisor. |
| Available destinations | Root-owned configuration maps a role and prepared destination to an exact gateway, expected certificate, device, model revision and workflow contract. Each role can have a different host. |
| Active destination | Operations and the terminal share the same locked, revision-checked selection. Preserve the selected role on reboot and outage. Only a deliberate selection changes it. |
| Worker lifecycle | The host operator starts and stops workers. The browser cannot provide a URL, GPU identifier, credential or command. The selector has no remote management privileges. |
| Model storage | Keep the [local S3-compatible store](../docker/storage/README.md) for repeatable tests. Separate the one-time importer from read-only model loaders. Engines mount verified caches read-only. Ubuntu keeps independent CPU weights and local embeddings. |

Permit the shared card only for the two registered roles of this Windows installation. Keep existing Linux GPU exclusivity, including reservations held by stopped installations. A change of route does not release ownership or resolve a pending save. An interrupted image stays with the original worker run until its outcome is known.

### Private access design

Use a fresh Ubuntu guest with a private outbound connection. Start on loopback with the native installer. Keep the Windows checkout, Linux working copy on ext4, root-owned release and runtime separate. Leave VirtualBox NAT rules, kernel changes and CPU pinning with the old guests. Verify [Hyper-V prerequisites](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/install-hyper-v) and the [Linux Secure Boot template](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/learn-more/generation-2-virtual-machine-security-settings-for-hyper-v) before building.

The [Windows trial](../CODEX.md#windows-gpu-and-storage-trial) left less than 1 GiB of commit headroom even with both VMs off. Measure capacity before each boot, build and concurrent trial. Run large builds and transfers separately. Stop on low memory or disk space, lost heartbeat or repeated timeouts. If the guest and workers cannot run together safely, record the shortfall and leave combined acceptance open.

Use the Tailscale clients on Ubuntu and Windows. Keep the Windows worker connection on the host side of WSL 2, following [Tailscale's WSL guidance](https://tailscale.com/docs/install/windows/wsl2). The following names and ports are proposed test values. Confirm availability before configuring them.

| Source | Destination | Intended access |
| --- | --- | --- |
| Approved personal devices | `svc:localai-chat` on HTTPS 443 | Chat listener only. Keep Open WebUI sign-in and closed registration. |
| Approved administration devices | `svc:localai-ops` on HTTPS 443 | Operations listener only. Require the independent operator login, session and CSRF checks. |
| Approved administration devices | Ubuntu SSH, if enabled | Key-only access with a pinned host key. Keep the VM console usable offline. |
| Registered Ubuntu application host | Windows TCP 8443 and 8444 | Forward unchanged TLS to the two loopback gateway ports. Each gateway verifies the client and role before forwarding. |
| Everyone else | These sites, SSH and gateways | No access. Keep raw model, search, storage, database and Docker control endpoints private. |

Prefer two [Tailscale Services](https://tailscale.com/docs/features/tailscale-services) on the tagged Ubuntu host with separate DNS names, grants and loopback listeners. Use different service names for the lab. A chat request must never reach Operations by changing a Host header. [Cookies share a hostname across ports](https://www.rfc-editor.org/rfc/rfc6265#section-8.5). Validate HTTPS, service approvals and the effective policy before enabling either site. Choose non-sensitive names because [certificate names can appear in public logs](https://tailscale.com/docs/how-to/set-up-https-certificates).

Review existing [grants and ACLs together](https://tailscale.com/docs/features/access-control/grants/grants-explained). A broad permission remains effective alongside a narrower one. Use [Serve TCP forwarding](https://tailscale.com/docs/reference/tailscale-cli/serve) for the worker gateways so their own mutual TLS reaches the intended peer. Keep Funnel off. Do not open router ports, publish LAN listeners, add subnet routes or enable arbitrary forwarding. If the access design cannot be enforced, keep remote access closed and resolve it in the lab.

## Migration and reversal

1. **Rehearse with synthetic data.** Keep `LocalAI-Phase1`, the parked restore and previous lab disks intact. Restore an old-format backup using its matching trusted code into an unused target, then upgrade on CPU. [Restore checks](../scripts/lib/maintenance.py) compare runtime files and workflows. Preserve the matching source for every retained archive.
2. **Freeze writes for the move.** Finish jobs, reconcile receipts and take a fresh encrypted backup. The backup procedure restarts writers. Prevent further use and shut down the old guest cleanly before opening the new installation. Recheck the exported checksum and prove recovery in isolation. Keep the identity separate.
3. **Restore on a clean owner target.** Follow the rehearsed sequence, verify data fingerprints on CPU and issue fresh network and worker identities. Admit one writer only. Validate the two sites before selecting images, then chat. After commissioning, select both desktop GPU routes unless the owner has made a different manual choice.
4. **Reverse safely.** Before new writes, withdraw the new routes and stop the new installation before resuming the untouched original. After new writes, first recover on CPU on the current host. Preserve and verify the latest data, then use a compatible, rehearsed migration back. If compatibility is uncertain, stop writes and preserve both copies. Never revert a live database by replacing its disk with a snapshot.

## Later work

After M36, plan a separate AWS trial for the same worker packages. Establish costs, permitted inference inputs and privacy controls before any cloud use. A remote model can receive conversation excerpts, retrieved passages or images even when saved data stays at home. Start with model storage and one image worker. Add chat and vision separately. Keep local choices usable throughout.

After development, repeat the clean install and restore on the spare laptop with a fresh host identity. Rehearse cold starts, lid and power behaviour, access from outside the home and recovery with the desktop and cloud workers unavailable. Transfer the service names only after withdrawing the previous host.
