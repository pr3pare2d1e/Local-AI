# LocalAI development handover

Updated 28 December 2026 UTC. Start with the [task ledger](tasks.md), [operator guide](docs/operations.md) and [test procedures](tests/README.md). The [requirements](PROJECT_REQUIREMENTS.md) and [architecture](docs/architecture.md) describe the original design.

## Where to resume

**Resume at [M09](tasks.md#2-build-the-hyper-v-lab) in the [Hyper-V and Tailscale plan](docs/migration-plan.md).** Preserve the CPU installation. Complete M01–M36 locally before any AWS work.

### M01 installation inventory

28 December 2026 UTC. The private evidence directory is `LocalAI-Lab/evidence/migration-20261228T135620Z` under the Windows home directory. It records VM and disk IDs, network mappings, model directories and revisions, images, source manifests, volume identities and GPU ownership. Both guests began powered off. They ran separately with pinned SSH, a single NAT adapter and loopback-only forwards. All seven volume markers matched their separate installations.

| Host | Release and observation | Remaining issue |
| --- | --- | --- |
| LocalAI-Phase1 | 124 files. Working copy, trusted deploy release, applied record and verified `edit-final01.tar` agree on `1cccf95a311037057b00916f330ea19f36782181e7fe8d17de241d79a231fea6`. All seven routes ready at 14:01 UTC. Image queue idle. Orderly shutdown verified. | Windows briefly had 906 MiB commit headroom during startup. Avoid overlapping VMs. |
| Parked projects on LocalAI-Phase1 | Dev and restore stopped. Earlier GPU lab deploy and restore stopped. The two restore snapshots refer to earlier releases by design. No pending image or switch journal, active GPU claim or outstanding legacy reservation found. | Preserve enrolled legacy trust and its release proof until retirement. |
| LocalAI-Acceptance | 122 files. Both releases and the working copy match `535de58a3a8977e801f751e075b38224f61f54c61d82d7e65973137cd9203630`. Its restore target already exists. All seven routes ready by 14:03:46 UTC, image queue idle, then orderly shutdown verified. | The 14:03:12 check caught three providers or apps still warming up. The later pass does not resolve WA06 or WA09. |
| Docker Desktop | Eight stopped trial containers and retained volumes. Both portable profiles name one trial installation and card. The earlier pairing belongs to the separate GPU lab. | No new inference or authority to reuse test identities. |

### M02 CPU recovery

28 December 2026 UTC. The protected Windows recovery folder is `LocalAI-Lab/backups/migration-20261228T135620Z`. Keep the separate age identity outside this folder. The evidence is in the M01 evidence directory. The original disks and all existing restore projects remain in place.

| Scope | Observations |
| --- | --- |
| LocalAI-Phase1 | Verified the running release and idle queue. All seven routes passed before and after backup and again before shutdown at 14:09 UTC. Confirmed power off. |
| Private export | `localai-deploy-20261228T140852Z.tar.gz.age` matched the guest and the independent Windows SHA-256 check at `d42c7b0fb828656e8d683bc0ab5baabb0434e171d5ad79bdc75dd7fd28af9432`. The matching `edit-final01.tar` has SHA-256 `5d29309fbbf6d54868a6c9a723fa893c4d5f3f05309e09faffc4a3d964485193`. |
| Isolated target | Fresh `LocalAI-M02-20261228` from the verified Ubuntu 24.04 image. One NAT adapter, two loopback forwards, console-pinned SSH, Docker Engine 29.10.2 and Compose 5.8.1. The transferred archive matched and all 124 trusted files verified against the M01 manifest. |
| Setup failures | The first cloud-init SSH reload ran before socket activation. A subsequent check stopped on a short read in a shell pipeline. Repeated the reload after activation, read the full SSH configuration and verified key-only access with forwarding disabled. No failed systemd units remained. The live VM held the seed DVD lock. Ejection succeeded after shutdown. |
| CPU dependencies | The isolated guest verified the Qwen 2B model and projector, SD-Turbo and local embedding assets. All 13 files also verified in a separate Windows copy, totalling 7,255,192,345 bytes. Three pinned images pulled and four application images built on Linux before decryption. |
| Private comparison | The matching restore accepted the age identity, archive, schema, release and workflows. The temporary `/run` identity was gone after decryption. Before service startup the independent installation and volume markers passed. Account, auth, chat, message, file, upload, secret and audit fingerprints matched. Both sides lacked memory, folder, knowledge and knowledge-file rows. Use populated synthetic records in M29. |
| Running restore | All seven routed checks passed at 14:50 UTC. The runner was active. Only Traefik had a mapped port. No Docker control mount, failed systemd unit or temporary recovery key remained. The second fingerprint comparison matched the archive. Private evidence includes the seven running image IDs. |
| Windows browser | Playwright 1.62.1 and a fresh Chrome profile restricted to the two local origins confirmed closed registration, chat sign-in, a WebSocket upgrade, a reopened conversation, authenticated saved image bytes and a separate Operations login with seven service rows. No separate non-image file, memory or citation fixture was available. |

The private recovery directory includes a restore guide and `RECOVERY.sha256` with SHA-256 `4c45b8e63e5ad29a39251d5a9e07af6bebc45c2f274e8303fb676cbe037beb03`. Verified every indexed file and the separate model manifest. `cpu-images.tar` has SHA-256 `701b21ccd49ced274bc6c818181cb65311911c86130667824d4006803868c214`. All 77 blobs passed verification. The seven Linux/amd64 image configurations match the layer lists from the running rehearsal. The original images remain on the original disk. Restore still performs builds and may require network access.

After the final idle queue and health check at 15:04 UTC, the temporary guest shut down cleanly. Verified exclusive disk ownership and removed only the temporary VM and its 27 GiB data disk. Both original VMs remain powered off with unchanged identities.

### M03 pre-cleanup baseline

28 December 2026 UTC. Saved `m03.tar`, `m03.manifest`, `m03.inventory-all.json` and logs in the M01 evidence directory. The archive hash is `c99c453f2784c33d8d90b338ebb4dfe0969d4ec709eb13423b6082fa3b086fb3`. The 215-file manifest hash is `01249c8a961003c976e5fddf9ac2cc6a0a5f8d50d4af47b0fd370e9209637b2d`. The inventory covers 74 test and support files, including 150 Python test definitions, 13 TypeScript tests and 23 browser scripts. Definitions include separate integration suites. Count actual executions from their individual logs.

| Scope | Result |
| --- | --- |
| LocalAI-Acceptance | Pinned SSH, separate ext4 working directory. The existing CPU release stayed at `535de58a3a8977e801f751e075b38224f61f54c61d82d7e65973137cd9203630`. Docker 29.10.2, Compose 5.8.1, Python 3.12.3 and ShellCheck 0.9.0. |
| Repository | Linux `verify.sh` passed in 96 seconds. Verified modes, LF, 74 Python files, 19 JSON files, 137 documentation links, shell checks, 129 Python tests, dev and deploy Compose matrices and both TypeScript production builds. A fresh run of both checked stages passed six backend and seven frontend tests. |
| Isolated fixtures | Two mTLS routes with 2 MiB transfers passed. The portable gateway passed 11 tests and the earlier Windows gateway passed six in disconnected containers. Both negative handshakes logged the expected missing-client-certificate rejection. No physical GPU trial. |
| Windows | PowerShell parsing, six preparation guard scenarios and the legacy isolated Compose render passed. Commit headroom was 19,353 MiB before boot, 13,101 MiB before the Linux check and 13,004 MiB after. The earlier 906 MiB owner sample and the interrupted Windows import remain risk evidence for M09. |
| WA06, failed previously | CPU browser generation exceeded the 30-minute limit under load. Reopening a saved image does not prove timely generation. Repeat at M18. |
| WA09, failed previously | Provider probes timed out repeatedly during transfer. Repeat with a controlled transfer at M18, separately from inference timing. |

### M04 dependency review

The [cleanup inventory](docs/cleanup.md) maps the 215-file M03 snapshot to 188 shared files, five host-specific files, 21 recovery-only files and one duplicate. The private `m04-map.json` lists the exact paths, imports and host references. Reviewed route rendering, release and backup checks, systemd templates, Compose inputs and runtime staging separately. Checked all 216 packaged paths after adding the inventory. No deployment changed.

### M05 shared worker client

The [common policy](docker/gpu/policy.py) now feeds both gateways and the earlier launcher's verified staging copy. [worker_client.py](scripts/lib/worker_client.py) centralizes TLS requests, strict health, run IDs, metrics, errors and reservation checks. [job_gate.py](scripts/lib/job_gate.py) binds recovery to the original request and worker. The portable client no longer imports the paired connector.

The isolated `m05.tar` on LocalAI-Acceptance had archive SHA-256 `25ff54b3bd73f27fd1458634eb35c18c9490579d8caaec3bf2f7a894c3fbf2fd` and manifest `7cea07ebe60f5e139faa7822305074d2e878096902fb46f6cb5a68ad7f846259`. Linux verification passed 133 Python tests, shell checks, both Compose matrices and production builds. Fresh checked stages passed 13 TypeScript tests. Disconnected routes and all 17 gateway tests passed, including negative client handshakes. Windows staging used the shared policy and rejected a modified hash. The running deployment remained at the M03 reference. Hardware tests remain open.

### M06 native binding

Native install and restore use one guest loopback port with CPU defaults. The [compatibility module](scripts/lib/legacy_vbox.py) handles explicit old NAT mode and its DMI and adapter restrictions. Removed the in-place dev binding change. The rendered Compose listener must match the manifest exactly.

LocalAI-Acceptance tested `m06.tar` with SHA-256 `d949df44c01948658f155cec2c516bbe88a158ab36572888ca66f3a3cc30e5ed` and manifest `71fd6099dba264202b8bf62c3a13f902933382acefdb6553cdb15fc0f7d8c789`. Linux checks passed 137 Python tests including archive tampering and binding rejection, ShellCheck, dev and deploy Compose matrices, production builds and 13 fresh TypeScript tests. On the live guest the native dev preflight passed without creating a target. Both earlier CPU manifests, volume identities, byte-for-byte environments and the NAT host checks passed. The original seven routes were still healthy. This does not establish Hyper-V acceptance.

### M07 per-role worker settings

The [native profile](docker/gpu/ubuntu.example.json) accepts either role or both. It pins the application and worker device identities, Tailscale IPv4 addresses and route, TLS name, gateway port, model revision and GPU per role. Separate authorities sign the two clients. Export, selection and probes use the role's validated destination. Parked modes retain their devices and endpoints. Existing host-only profiles remain readable in the [compatibility module](scripts/lib/legacy_vbox.py).

The first M07 test run exposed a malformed-input fixture argument collision and an unhandled missing profile under a mocked permission check. Both were corrected and retested on LocalAI-Acceptance with `m07b.tar` SHA-256 `0e4b4b3740582704b6bbf466a766a4d066d1fcb5770b894220d770028268beb6`, manifest `9efb9e8f0d89b7533ab028fdab75c6f4f6d16d97bda48d3d17d0826070ddfd24`. ShellCheck, both Compose matrices, production builds, 144 Python and 13 fresh TypeScript tests, Windows checks and six capacity cases passed. Synthetic tests covered one or two hosts, missing roles, reassignment, stale selections and lost or conflicting ownership. The isolated Traefik fixture rejected swapped credentials, transferred 2 MiB through each authenticated route and passed all 17 gateway tests. The deploy and restore CPU identities had no reservations or selectors. Both candidate and installed checks found all seven deploy routes healthy. Real Tailscale connectivity, gateway binding and physical execution remain later tests.

### M08 disposable lab checks

[Lab registration](tests/lab.md) replaces the old hostname and forwarding shortcuts. The Windows checks verify the expected VM, disk and switch IDs, Secure Boot, power state and heartbeat. Pinned SSH compares the same record against the Ubuntu firmware identity, reviewed release, mode, applied origins, volume labels and marker. Browser tests verify the target before loading credentials. Lab timings and benchmark comparisons reject mixed target digests. The legacy owner handover requires an explicit flag and still permits only its three narrow scenarios.

LocalAI-Acceptance tested `m08.tar` SHA-256 `df4d1bbac0bdb0a7643838223af2e413c083a171b33aef54d85d3c764d90b14f`, manifest `e3bac25844258e2cc0fc48352d951a24c5eea2b732dbe606a93e89e88c6093f9`. The private comparison with M03 retained all 74 test and support paths and added seven. Of the original 163 named tests, 162 retain their names. The port-only trial guard test was replaced by a registration check and additional owner and stale target refusals. The inventory now counts 183 named tests. Linux checks passed 149 Python tests, 13 fresh TypeScript tests, ShellCheck, production builds and both Compose matrices. The disconnected mTLS and gateway checks passed both routes and 17 tests.

Windows validated both simulated VM power states, rejected 13 bad configurations and three low capacity cases, passed the six earlier capacity cases and rejected a changed VM ID. Browser target checks passed. Headless Chrome exercised the compiled Operations UI with all requests intercepted, including standby, CPU recovery, cancellation, stale selection and reconnection. On the actual old VM both deployment and restore were refused as lab targets. All seven original deploy routes remained ready. The idle acceptance VM shut down cleanly. Both original VMs are off. This is the cleanup baseline. Live Hyper-V and private browser results are still required.

### M09 Windows host preflight

**Resume with the operator present.** Windows canceled the administrator request to start the signed DISM feature installation with `/NoRestart`. DISM did not start. A second query found all seven Hyper-V features disabled, no pending servicing restart and the same boot time. No restart was scheduled. Do not restart solely for the canceled request. The next step is to coordinate a new local administrator approval and a separate restart window. After successful feature installation and restart, run the [host check](tests/integration/host-check.ps1) using pre-change boot UTC `2026-12-25T22:01:11.1125860Z` and the [host procedure](docs/operations.md#windows-host-preflight). Verify WSL 2 and Docker Desktop again and record the real Hyper-V result before M10.

**Observed before the change, 28 December 2026.** Windows 11 Pro 26H2 build 26300.10251, 64-bit i9-12900K, 16 cores, 24 logical processors, 31.78 GiB RAM, 39.78 GiB commit limit and an 8 GiB system-managed page file. Hypervisor, hardware DEP, virtualization security, Virtual Machine Platform and WSL are active. The three processor virtualization fields were false under the running hypervisor. `systeminfo` explicitly reported that these prerequisites were hidden. Active hypervisor support and a functioning WSL 2 kernel are the available evidence. No firmware, security, page file or group change was made.

Docker Desktop 4.84.0 ran Linux Engine 29.6.2 with Compose 5.3.1 on WSL 2.4.11.0 and kernel 5.15.167.4. The Ubuntu distribution remained stopped. No Docker Desktop container was running. The RTX 3070 Ti reported 8,192 MiB and driver 610.88. A PowerShell conversion issue in the initial WSL version display was corrected and the inventory repeated.

| Observation | Minimum available RAM / commit | Free disk / VRAM | Interpretation |
| --- | --- | --- | --- |
| 12 samples, original VMs off, Desktop online | 17,685 / 16,912 MiB | 91.6 GiB / 6,606 MiB | The 6 GiB CPU lab budget fits at this point. |
| 7 samples during repository checks, 6 GiB VirtualBox acceptance guest and Desktop online | 13,675 / 12,847 MiB | 91.7 GiB / 6,578 MiB | No GPU workers. Hyper-V remains untested. |

The original VDIs occupy 106.91 GiB in aggregate, the protected backup directory 9.84 GiB and Docker's data VHDX about 60.95 GiB by file length. Existing files are already reflected in free space. The [planning allowances](docs/operations.md#capacity-and-stop-criteria) keep 4 GiB RAM and commit and 12 GiB disk in reserve. Initial CPU provisioning allows 61 GiB additional growth. The fresh combined stress estimate needs 127 GiB free including reserve, exceeding this sample by 35.4 GiB. Its startup RAM and commit allowance of 19,456 MiB also exceeds both sampled minima. This is a planning estimate. Recalculate from actual outstanding work before large builds and measure before admitting both workers. No shared Docker cleanup or removal of unrelated data was performed.

**M09 validation.** LocalAI-Acceptance verified the separate 225-file `m09.tar` with archive SHA-256 `e7ac46a7034f3644a627ce79091d5037a51e0a47087d7a901d495f2585d6d459` and manifest `42caf26d237fd06aa8e46800f77e25afec5e1d0e6b109f3441c73bfc135078a6`. The original release stayed unchanged. ShellCheck, 149 Python and 13 TypeScript tests, both Compose modes, production builds, both private routes and 17 gateway tests passed. Windows verified the 74 original test paths, 13 invalid VM states, eight capacity refusals, six preparation guards and browser target checks. The new host check correctly rejected the unchanged boot and unavailable Windows features. The installed services passed all seven route checks and the image queue was idle before shutdown. The original VMs were confirmed off after testing. The host baseline passed for CPU sizing and refused the conservative combined estimate. No Hyper-V guest, Tailscale enrollment or cloud work has started.

### State recorded before migration

The following is the last recorded pre-migration state. Recheck it before implementation. The Windows trial demonstrated concurrent progress on one GPU. End-to-end routing from Ubuntu is still open.

| Environment | Last recorded state |
| --- | --- |
| Windows checkout | Contains the CPU and GPU candidate, Docker storage simulation and source cleanup. No promotion to the owner installation. |
| `LocalAI-Phase1` | Powered off after an orderly shutdown. At 11:12:55 UTC on 28 December, all seven services and routes were ready and the runner was active. The last verified Ubuntu working copy and trusted release matched the 124-file saved-image release below. |
| `LocalAI-Acceptance` | Powered off. Separate 6,144 MiB guest with loopback ports 17480 and 22402. No second adapter. Use this guest for acceptance. |
| Earlier `localai-gpulab-deploy` | Isolated synthetic project on the owner VM. Stopped with volumes retained, lab units disabled and temporary forwarding removed. It shares the owner's kernel and cannot prove an independent reboot. |
| Windows Docker Desktop | Test engines, gateways and storage stopped. Keep model storage, verified caches, pairing and recovery assets outside the checkout. AWS remains a future target. |

Keep the Windows source, Ubuntu `~/src`, trusted release and runtime data separate. The running application gets persistent chats, projects, files, memories and saved images from Open WebUI on Ubuntu. Remote workers receive the inputs needed for each request. The S3-compatible store holds model assets. Embeddings stay on CPU.

## Development history

### 26–27 December · Phase 1

- Built the seven-service Ubuntu stack. Traefik separates the two loopback browser sites from private inference and search. The authenticated operations API uses a restricted Linux runner. Keep the separate operator login, action allowlist and container isolation.
- Verified streaming, saved chats, folder isolation, manual knowledge sync, memory, vision, mixed text and images, tool permissions and opt-in web search. Fixes prevented implicit memory writes and excluded recalled memories from transcript-only questions. The assistant alias remains available during provider recovery.
- The 122-file release passed T01–T40 and A01–A08. Evidence included a clean acceptance installation, browser journeys with synthetic accounts, model and application replacement, cold boot, encrypted restore and rollback. The accepted manifest SHA-256 was `535de58a3a8977e801f751e075b38224f61f54c61d82d7e65973137cd9203630`.
- Two acceptance guest kernel panics and intermittent owner guest pauses led to [VirtualBox mitigations](docs/operations.md#guest-kernel-and-crash-recovery). The underlying timing issue remains unresolved. The owner guest has five vCPUs, four available to services, 8 GiB RAM and 12 GiB swap.

### 27 December · Saved image editing

Deployed the 124-file release to `LocalAI-Phase1`. Its `SOURCE.sha256` digest is `1cccf95a311037057b00916f330ea19f36782181e7fe8d17de241d79a231fea6`. The owner browser and SSH mappings use Windows loopback ports 80 and 22401.

- `local-assistant` uses Qwen3.5 2B Q4_K_M with its F16 projector in [alternative.json](models/alternative.json). SD-Turbo handles images. MiniLM handles retrieval. See [model assets](models/README.md) before replacing a pair.
- Follow-up edits use the saved Open WebUI image and preserve the original. Development tests reopened the original and edit with ComfyUI stopped. Post-deployment checks covered both logins, private routes, streaming, a tool call, database integrity and saved data fingerprints.
- The encrypted pre-update backup `localai-deploy-20261227T114123Z.tar.gz.age` matched on Ubuntu and Windows. Earlier restores were tested separately. This specific backup was checksum-verified only.

### 27 December · Processor selection

[G01–G40](docs/gpu-and-cpu-processing.md) introduced independent processor assignments, private worker routing, health reporting and rollback. The isolated lab exercised CPU workers, switching, failure handling and restore. Native NVIDIA hardware acceptance remains open.

### Fixed CPU benchmark

Historical warm medians in seconds from the shared VirtualBox lab. Each workload had two warm measurements after a cold request. The concurrent row gives a separate duration for each workload.

| Chat | Vision | Generate | Edit | Chat during generation | Generation during chat |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 31.82 | 51.60 | 145.46 | 189.69 | 223.16 | 257.93 |

Repeat the matched CPU baseline on the acceptance candidate. These measurements lack the recolor case and use a different route from the Windows trial.

### CUDA image export and import

Ubuntu built and imported the CUDA ComfyUI archive, verified all 11 layers and checked offline startup and rejection without a GPU. The export SHA-256 was `5221c74032450977214fec3750b3cc1eb7cd2b02c27666a0ba0dab1bd5280016`. VirtualBox provided no CUDA device. This run verified packaging only.

### 28 December · Windows image connector

The original [image-only path](docs/windows-transport.md) used a paired connector and relay. Retain it for recovery and development. The [Windows acceptance ledger](tasks.md#windows-acceptance-decision-on-28-december-2026) records two failures. WA06 exceeded the browser deadline even though the image later reopened with matching bytes. WA09 saw repeated CPU health probe timeouts during transfer. Windows memory pressure interrupted a large import. Never retry an uncertain image job until it has been reconciled.

### Windows GPU and storage trial

The revised [Docker setup](docker/README.md) uses two inference URLs and one storage URL. Chat and vision share one worker. Generation and editing share the other. Both workers can use the same physical GPU. Ubuntu owns selection and monitoring. The operator manages worker lifecycle on the remote host. The new setup runs independently of the earlier Windows connector.

**Ubuntu staging.** The 212-file candidate with manifest digest `ddd415078bd13f0a2467b1f22f12a209bd195ca66518ee5bfc7942e52f0f35a7` passed 128 repository tests. Separate checks covered Traefik with synthetic mutual TLS peers and eight offline checks in a patched Open WebUI image. This predates the final Windows observer change and source cleanup.

**Windows-only trial on 28 December.** With both VMs off, Docker Desktop and WSL 2 ran isolated test variants on the RTX 3070 Ti.

- Verified all 7,163,624,432 model bytes through the TLS storage endpoint. Both workers filled empty caches and verified them again with storage offline. Anonymous and cross-role access were denied.
- The image observer switched to `--highvram` after GrowMask failed when converting a CUDA tensor to NumPy. The text trial needed the NCCL library directory. Both trials reused verified, read-only dependencies. Clean builds of the standard worker images still need verification.
- Single direct requests took 0.388 s for chat, 0.215 s for vision, 5.936 s for generation, 4.981 s for editing, 4.147 s for recoloring and 4.704 s for darkening. CUDA counters advanced for both workers during chat with generation and vision with editing. Image checks included output hashes, color changes and simulated save acknowledgement.
- Windows commit headroom fell below 1 GiB during startup even with both VMs off. The trial did not exercise Ubuntu routing, real chat persistence, live switching or the matched speed comparison.

## 28 December · Source cleanup

The 214-file checkout separates [dashboard tables](frontend/src/StatusTables.tsx) from polling and actions. Both policy test entry points import [the same five tests](scripts/test/tool_policy.py). This removes the need to extract and execute selected methods from another test file. The cleanup also removed unused imports, bindings and test helper exports.

The archive comparison retained all 150 Python test methods and the same 154 assertions across the affected unit and policy suites. Docker, Windows, model and integration-test files matched the original byte for byte. The installed release and owner data were left untouched.

The original 212-file checkout and full historical log are preserved outside OneDrive in `%USERPROFILE%\LocalAI-Lab\cleanup-20261228T124218Z` as `before.tar` and `CODEX-original.md`. The archive SHA-256 is `7469841d2a09dc671d968307a4912c851efda930ac6501b43397c383eff08091`. This is a source snapshot. It contains no owner data or recovery key.

| Check | Result for the cleaned checkout |
| --- | --- |
| Disposable Ubuntu 24.04 container | Source inventory, LF, Linux modes, Python, JSON, packaged links and ShellCheck passed. The same 129 repository tests passed before and after cleanup. Both Compose modes resolved all four workload combinations. |
| Additional comparisons | Service status matched for all 96 combinations of presence, running, restarting, external, readiness and route flags. All five shared tests passed in isolation. Browser harness and PowerShell syntax checks passed. |
| Isolated gateways | 11 portable and 6 legacy gateway tests passed with synthetic peers. |
| Operations applications | Both TypeScript builds, unused-symbol checks, 6 backend and 7 frontend tests and both production Docker builds passed. |
| Offline Chrome | The processor test passed. Text, controls and screenshots matched the original build across 24 desktop and mobile views. |
| Live acceptance | Neither VM was started. No installed-image policy rerun, live guest browser test, physical inference, deployment or restore took place during cleanup. |

## 28 December · Migration planning

The [migration plan](docs/migration-plan.md) and [active task list](tasks.md#localai-migration-tasks) supersede the proposed VirtualBox rollout. This revision changes documentation and its packaging inventory only. The earlier 214-file count describes the checkout before the plan was added.

| Scope | Observed result |
| --- | --- |
| Planning checkout | The packaged inventory contains 215 files. Disposable Ubuntu 24.04 validation covered LF, Linux modes, packaged links, Python, JSON, ShellCheck, both Compose modes and the CPU/GPU combinations. |
| Windows application checks | Both TypeScript builds passed. Six backend tests and seven frontend tests passed in temporary copies. |
| VM and release | No VM migration, application deployment or owner data change. The last recorded CPU release above remains the reference for M01. |
| Open checks | Hyper-V capacity, private access, routed GPU execution, WA06, WA09, matched timings and migration recovery still require live evidence. |

## Superseded VirtualBox acceptance sequence

These steps preserve the previous trial procedure for reference. Use the [active checklist](tasks.md#localai-migration-tasks) for new work. It carries forward the tests and replaces the VirtualBox adapter changes.

1. Run [lab readiness](tests/integration/lab-readiness.ps1) in PowerShell 7. Check available commit for the guest, Docker, build and safety margin. Use only `LocalAI-Acceptance` and synthetic data. Keep `LocalAI-Phase1` on its verified CPU release.
2. Package with [source.py](scripts/lib/source.py) and record the archive and manifest digests. Verify the exact candidate in Ubuntu with [verify.sh](scripts/test/verify.sh). Run [installed policy checks](scripts/test/webui_policy.sh) against the verified patched image. Establish CPU cold boot, browser deadlines and health under load before adding the second adapter.
3. Follow [two-worker acceptance](tests/README.md#two-worker-acceptance) and the [operator guide](docs/operations.md#private-docker-workers). Verify the dedicated host-only link, firewall isolation, mutual TLS, model loading and offline cache starts. Run real inference for both roles after setup or changes.
4. Test all four processor combinations from both the dashboard and Linux commands. Verify manual CPU recovery with an offline GPU, simultaneous progress, restart persistence, interruption handling, image quality and saved outputs. Keep the original worker available for unresolved jobs.
5. Compare matched runs including transfer and verified guest saves. **Generation, editing and recoloring must each beat their CPU warm median.** Record the combined workload separately. Complete browser, fresh-install, upgrade, isolated restore and rollback checks on the same release before considering promotion. Record the VM, release, results and unresolved failures in the [ledger](tasks.md#revised-docker-gpu-and-s3-candidate).
