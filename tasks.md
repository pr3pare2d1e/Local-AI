# LocalAI migration tasks

[Migration plan](docs/migration-plan.md) · [Requirements](PROJECT_REQUIREMENTS.md) · [Handover](CODEX.md) · [Previous results](#phase-1-delivery-record)

**Resume at M09.** AWS is deferred through M36. Work in order. Finish each section and record its evidence before continuing. This sequence replaces the proposed VirtualBox rollout in R01–R30. Prior results stay attached to their original releases.

**M09 awaits local administrator approval.** Windows canceled the request before enabling Hyper-V. No restart is pending from this attempt. See the [host evidence and next check](CODEX.md#m09-windows-host-preflight) before retrying. M10–M36 remain open.

Use synthetic accounts and data for all destructive, fault and performance tests. Keep the owner on the verified CPU release through M30. Work on owner data only for protected backup, recovery verification and the planned cutover. Store sensitive evidence outside the project and OneDrive.

## 0. Protect the current installation

- [x] **M01 · Identify every installation.** Record VM and disk identities, power state, networks, release and working copy digests, images, volume markers, model revisions, pending jobs and GPU claims. Distinguish `LocalAI-Phase1`, `LocalAI-Acceptance`, the parked restore and older labs. Resolve discrepancies before writes.
- [x] **M02 · Establish recovery.** Preserve the trusted CPU release, compatible images, source archive and model files. Verify an encrypted backup away from the VM and access to its separate recovery identity. Prove a matching isolated restore before retiring dependencies. Keep the original disks and existing restore intact.
- [x] **M03 · Capture the baseline.** Package the current checkout with [source.py](scripts/lib/source.py), record both archive and manifest digests and run [repository checks](scripts/test/verify.sh) on Linux. Record existing failures, Windows memory pressure, WA06 and WA09 separately. Save the test inventory for comparison.

**Exit** — A recovery package is usable, every resource has an owner and the pre-cleanup results are reproducible.

## 1. Clean up the source

- [x] **M04 · Map retained and obsolete code.** Trace imports, generated routes, systemd units, Compose files, source inventory, scripts, test fixtures and documentation. Mark each item as shared, host-specific, recovery-only or removable. Record which test replaces each obsolete check.
- [x] **M05 · Separate shared worker logic.** Consolidate the duplicated [Windows gateway](windows/worker/gateway.py) and [portable worker](docker/gpu/policy.py) request policies. Extract health freshness, run IDs, error handling, metrics and reservation checks used by [remote.py](scripts/lib/remote.py) from the legacy connector. Preserve workflow restrictions, CUDA measurements and save acknowledgements.
- [x] **M06 · Remove hypervisor assumptions from normal installation.** Separate the native loopback path in `core.py`, `project.py` and `stack.py` from VirtualBox DMI, NAT and adapter checks. Isolate old manifest support. Test safe CPU defaults and rejection of unknown bindings. Keep restore and trusted-release checks strict.
- [x] **M07 · Define per-role remote settings.** Update `compute.py`, `remote.py`, `processor.py`, probes and templates. Validate each prepared destination independently, including network identity, TLS name, port, model, role and GPU. Test one host, two synthetic hosts, absent roles and wrong identities. Preserve resource ownership across modes.
- [x] **M08 · Replace fixed lab assumptions.** Update readiness, resource sampling, CPU/GPU trials, persistence, parking, benchmarks and browser fixtures. Match a dedicated lab ID, expected VM, installation, volume and origins. Test refusal of owner targets and stale settings. Compare the test inventory and rerun the baseline.

**Exit** — No new installation depends on VBoxManage, `10.0.2.15`, adapter numbering or a single Windows GPU hostname. Keep the old transport recoverable until M25.

## 2. Build the Hyper-V lab

- [ ] **M09 · Prepare the Windows host.** Verify edition, firmware virtualization, Hyper-V features and Docker Desktop compatibility. Budget RAM, commit, GPU memory, disk, swap, build space and recovery copies for the combined load. Set stop thresholds. If Hyper-V needs enabling, schedule the host reboot and recheck WSL 2 and Docker afterwards. Preserve Windows security settings and unrelated workloads.
- [ ] **M10 · Create a disposable guest.** Use a new Generation 2 Ubuntu Server 24.04 LTS VM, verified installer, dedicated VHDX outside synced storage, Linux Secure Boot and one outbound NAT connection. Record VM identity, route and firewall state. Verify console recovery, time sync and key-only administration. Do not clone the owner disk.
- [ ] **M11 · Install the CPU stack.** Install native Docker Engine, Compose, systemd dependencies and verification tools. Transfer a hashed package to ext4 and extract with Linux permissions. Test `dev` and `deploy` separately without `--virtualbox`. Verify loopback exposure, seven services, runner, selector, model hashes and independent volumes.
- [ ] **M12 · Test independence.** Stop the lab GPU workers and model store. Cold boot, exercise CPU chat, vision, generation, saved edits and retrieval with synthetic data, inspect repeated health checks and restart one allowed service. Test graceful shutdown and reboot persistence. Capture timings for the later browser retest.

**Exit** — The Hyper-V lab runs from a clean package with only Linux dependencies. No provider is published. Windows browser acceptance follows private access setup.

## 3. Restrict access with Tailscale

- [ ] **M13 · Design the access policy.** Check client versions, service availability, tag ownership, DNS, certificate naming and existing grants and ACLs. Save the current policy privately. Test the [access matrix](docs/migration-plan.md#private-access-design) with the same owner on a chat-only phone and an admin PC, plus a denied peer. Resolve broad overlapping grants without disrupting unrelated devices.
- [ ] **M14 · Enrol the lab.** Identify the Windows host and give the Ubuntu lab its own restricted identity. Keep worker networking on Windows outside WSL. Prove separate lab service names, approvals and private HTTPS with synthetic loopback endpoints first. Verify only intended routes, no Funnel, no public forwards and no LAN access. Practise withdrawing just the new mappings.
- [ ] **M15 · Configure the two web origins.** Separate the Traefik listeners and update routes, generated environment, WebUI URL and CORS, Fastify host and origin checks, frontend links, health probes and browser tests. Accept only the exact approved site per listener. Preserve loopback recovery, closed registration, secure host-only cookies, CSRF checks and independent sessions.
- [ ] **M16 · Connect the gateways.** Update [GPU Compose](docker/compose.gpu.yml) and [binding checks](docker/gpu/gateway.py) together for Windows loopback and Tailscale TCP forwarding. Pin the authorized peer and per-role TLS identities in Ubuntu. Test synthetic peers from both Ubuntu and Traefik. Reject swapped roles, invalid certificates, stale runs and connections from other devices.
- [ ] **M17 · Verify boundaries in browsers.** From Windows and a mobile device off the home LAN, test authorized HTTPS, login, streaming, WebSockets, uploads and saved results. Deny chat-only access to Operations and SSH, wrong Host and Origin, cross-site cookies, anonymous sessions, direct provider access and LAN access. Test revoked access and certificate replacement.
- [ ] **M18 · Retest WA06 and WA09.** Finish the CPU browser image and caption within the [30-minute deadline](tests/e2e/webui.cjs) and reopen the verified result. Require repeated provider checks to pass during a controlled transfer, separate from timing runs. Disconnect the lab guest from Tailscale and verify local CPU recovery, then reconnect and confirm the same access boundaries and selections.

**Exit** — Record both allowed and denied observations. A green health screen alone cannot close either historic failure.

## 4. Prove the reusable worker on Windows

- [ ] **M19 · Build from clean inputs.** Package one shared implementation in `docker/gpu` with independently runnable text and image roles. Test standalone and paired Compose definitions. Verify pinned dependencies, NCCL loading and the image mask fix without trial-only mounts. Keep engines isolated, scratch bounded and GPU access limited to engines.
- [ ] **M20 · Verify local model delivery.** Seed only approved weights into the private local store. Test scoped reads, denial of writes and cross-role access, empty caches, offline restart, corrupt files, mismatched projectors and interrupted replacement. Keep the last verified set and separate CPU copies.
- [ ] **M21 · Run images first.** Through Ubuntu, generate, edit, recolour and darken. Check captions, visual quality, source preservation, saved file digests and matching request, worker run, job and CUDA evidence. Reopen versions with worker scratch unavailable.
- [ ] **M22 · Add text and vision.** Verify streamed replies, tools, vision and alias stability. Overlap chat with generation and vision with editing. Require request-specific GPU counters to advance for both roles during each shared interval on the RTX 3070 Ti. Record peak host and GPU pressure.
- [ ] **M23 · Check both controls.** Exercise CPU/CPU, CPU/GPU, GPU/CPU and GPU/GPU from Operations and Ubuntu. Check selection versus verified execution, manual and periodic health, session expiry, conflicting changes, stale confirmations, reboot, offline CPU selection and reconnection. Reject all remote restarts. A refresh must never start inference.
- [ ] **M24 · Interrupt and recover.** Interrupt a stream, upload, submission, download, save, acknowledgement and switch. Reconcile the original run and digest without replay. Keep confirmed images if captions fail. Verify that a timeout cannot free a reservation, a busy role cannot switch and the other role can finish. Test orderly stop and unexpected loss.

**Exit** — Both roles pass on physical hardware through the application. Simulated responses, direct worker timings and readiness alone cannot establish this result.

## 5. Retire old code and qualify the release

- [ ] **M25 · Retire obsolete dependencies.** With matching tools, reconcile old claims, journals, trust and unfinished work. Stop retirement on unresolved ownership. Preserve a verified rollback package. Remove obsolete Windows launchers, signing, pairing, connector, relay, VirtualBox-only branches and tests from the active package once replacement coverage exists. Preserve recovery tools with their releases.
- [ ] **M26 · Freeze the cleaned candidate.** Update the [source inventory](sources.list), links, guides and test procedures. Verify UTF-8 LF, executable Bash entries, manifest integrity, ShellCheck, Python, both TypeScript apps and production builds, both Compose modes, four selections and standalone worker builds. Record final digests. Repeat the checks from M11–M24 on this package, including a clean install on an independent target.
- [ ] **M27 · Repeat A01–A08.** Run installed WebUI policy checks and Windows browser journeys on CPU and GPU. Include temporary chats, project isolation, manual sync, retrieval passages, memory, explicit transcripts, tools, search consent, blocked private and tailnet destinations and image history. Verify audited, confirmed restarts for local Open WebUI, llama.cpp, ComfyUI and SearXNG only.
- [ ] **M28 · Compare like for like.** Follow the [matched benchmark](tests/README.md#two-worker-acceptance) on Hyper-V with chat on CPU. Match models, inputs, seeds, workflows and load. For each path and case record three independent cold starts, separate warm-ups and at least three warm samples through verified Ubuntu save. Require strictly lower GPU warm medians for generation, ordinary edits and recolouring individually. Report combined work and startup separately.
- [ ] **M29 · Restore and upgrade.** Rehearse the original CPU release to cleaned release transition with synthetic records. Test encrypted backups on CPU, both GPUs and an idle offline worker. Restore each to an unused target with matching trusted code. Require `--local-cpu` for external assignments. Compare accounts, database, index, memories, uploads, saved images, credentials and audit. Verify exclusion of worker keys, live claims, caches and scratch.
- [ ] **M30 · Prove reversal.** Write new synthetic data after upgrade. Prove CPU recovery, then separately rehearse software reversal without losing new writes. Test key rotation, route withdrawal, schema incompatibility and interruption. Record WA01–WA16 dispositions and the release decision. A failed, missing or tied required measurement blocks cutover.

**Exit** — One exact package has reproducible security, recovery, browser, hardware and performance evidence. A package change reopens the affected checks.

## 6. Move the owner installation and close the phase

- [ ] **M31 · Prepare a clean owner VM.** Repeat the capacity and Hyper-V checks. Use a separate disk, identities, origins, browser profile and protected evidence area. Keep routes closed. Release or park lab resources safely and verify the intended GPU is available.
- [ ] **M32 · Freeze and protect owner data.** Follow the [cutover procedure](docs/migration-plan.md#migration-and-reversal). Drain jobs, prevent new writes, verify the fresh encrypted export and separate key, and prove its isolated restore. Shut down the original cleanly and leave the original disk untouched.
- [ ] **M33 · Restore on CPU.** Restore the matching owner release to the new target, then apply the qualified upgrade on CPU. Verify saved data fingerprints, independent accounts, permissions, model pair, runner and seven services before opening access. Keep one writable installation.
- [ ] **M34 · Commission private access.** Issue fresh owner network and worker identities. Verify both HTTPS sites and the denial matrix. Select images, then chat, using synthetic inputs. Exercise manual CPU recovery, cold boot and both controls. Record the final selections and observed execution.
- [ ] **M35 · Hand over and reconcile.** Verify a fresh post-move backup and isolated recovery. Update the operator guide, diagrams, commands, tests and release record. Account for retained and reclaimed LocalAI assets. Preserve original recovery media, unrelated projects, software and unique data. Never run global cleanup.
- [ ] **M36 · Record the local release decision.** Check M01–M35 against the final evidence, list outstanding failures and verify the old VM is offline. Record the active host, trusted release, working CPU fallback, two authorized GPU routes and tested rollback. Only a recorded pass closes the pre-AWS work.

## Evidence and traceability

Record each run separately in [CODEX.md](CODEX.md). Use a safe reference to private evidence. Keep identifiers that could grant access, private logs and owner content out of this ledger.

| Tasks | VM or host and mode | Release and image digests | Test or command | Observed result | Unresolved failure or next retest |
| --- | --- | --- | --- | --- | --- |
| M01 | VirtualBox guests, Windows Docker | [Inventory](CODEX.md#m01-installation-inventory) | Pinned SSH, manifest and marker comparison, route checks | Passed on both guests, both returned to powered off | Host commit fell below 1 GiB during owner boot. Measure before each trial. |
| M02 | LocalAI-Phase1 deploy, Windows | [CPU recovery](CODEX.md#m02-cpu-recovery) | Encrypted backup and off-VM checksum | Export matched, all seven routes ready, orderly shutdown | Original disks retained. |
| M02 | LocalAI-M02-20261228 restore | [Matched release](CODEX.md#m02-cpu-recovery) | Authenticated restore, fingerprints before and after service startup, route and port checks | Matched data and independent volume. Seven routes passed. | Seven images and 13 model files verified separately. Temporary guest retired. |
| M02 | Windows Chrome, isolated restore | [Matched release](CODEX.md#m02-cpu-recovery) | Both logins, chat, WebSocket and saved image | Passed on loopback port 18082 | Exercise absent fixtures with synthetic data in M29. |
| M03 | LocalAI-Acceptance, separate ext4 checkout | [Baseline](CODEX.md#m03-pre-cleanup-baseline) | Linux verify plus fresh TypeScript checks | Passed, 129 Python and 13 TypeScript tests | Deployment unchanged. |
| M03 | Disconnected containers | [Baseline](CODEX.md#m03-pre-cleanup-baseline) | Private routes and both gateways | Two mTLS routes and 17 gateway tests passed | Synthetic only. |
| M03 | Windows | [Baseline](CODEX.md#m03-pre-cleanup-baseline) | PowerShell and Compose | Six guard scenarios passed | Capacity, WA06 and WA09 remain open. |
| M04 | Windows checkout | [Dependency review](docs/cleanup.md) | Source and consumer trace, inventory comparison | 215 baseline entries classified with replacement tests | Preserve old releases and trust through M25. |
| M05 | LocalAI-Acceptance and Windows | [Shared client](CODEX.md#m05-shared-worker-client) | Full repository checks, stage and tamper test | 133 Python, 13 TypeScript and six capacity cases passed | No deployment change. |
| M05 | Disconnected fixtures | [Shared client](CODEX.md#m05-shared-worker-client) | Two mTLS routes and both gateways | 17 tests passed | No physical inference claim. |
| M06 | LocalAI-Acceptance, isolated checkout | [Native binding](CODEX.md#m06-native-binding) | Linux repository checks | 137 Python and 13 TypeScript tests passed | Hyper-V deployment is M11. |
| M06 | LocalAI-Acceptance, live guest | [Native binding](CODEX.md#m06-native-binding) | Native dev preflight, existing deploy and restore identity checks | Loopback and CPU defaults verified. All original routes ready. | No new installation created. |
| M07 | LocalAI-Acceptance and Windows | [Role settings](CODEX.md#m07-per-role-worker-settings) | Repository, synthetic peers and reservations | Corrected two test failures. 144 Python and 13 TypeScript tests passed. | No host network change. |
| M07 | Isolated Traefik and live CPU | [Role settings](CODEX.md#m07-per-role-worker-settings) | Separate mTLS clients, 17 gateway tests and CPU checks | Both clients and all seven original routes verified | Actual peer and GPU commissioning deferred to M16 and M19–M24. |
| M08 | LocalAI-Acceptance, isolated checkout | [Cleanup baseline](CODEX.md#m08-disposable-lab-checks) | Inventory and full checks | 74 original test paths retained, 149 Python and 13 TypeScript tests passed | VirtualBox host compatibility retained for recovery. |
| M08 | Windows fixtures and disconnected gateways | [Cleanup baseline](CODEX.md#m08-disposable-lab-checks) | VM, record, capacity, mTLS and route refusals | Simulated configurations and 17 gateway tests passed | Live Hyper-V verification follows M09. |
| M08 | Chrome, offline UI | [Cleanup baseline](CODEX.md#m08-disposable-lab-checks) | Processor controls with all requests intercepted | Passed | No live user data or GPU evidence. |
| M08 | Existing guest | [Cleanup baseline](CODEX.md#m08-disposable-lab-checks) | Registration refusal | Both earlier targets rejected. Seven routes healthy before shutdown. | Both original VMs off. |
| M09 | Windows 11 Pro, original VMs off | [Host preflight](CODEX.md#m09-windows-host-preflight) | Edition, virtualization, driver, WSL 2, Docker and capacity | CPU budget fits. Combined estimate exceeds observed headroom. | Recheck peak demand before combined work. |
| M09 | Windows servicing | [Host preflight](CODEX.md#m09-windows-host-preflight) | Signed DISM feature request with automatic restart suppressed | Administrator prompt canceled. All seven features still disabled. | **Blocked.** Coordinate a new UAC approval and restart window. Verify after reboot before M10. |
| M09 | LocalAI-Acceptance and Windows | [Host preflight](CODEX.md#m09-windows-host-preflight) | Repository, hardware simulation and negative preflight checks | 149 Python, 13 TypeScript and 17 gateway tests passed. Unchanged boot and missing features refused. | Both original VMs returned to off. Live Hyper-V checks pending. |

Use separate rows for repository, simulated, live guest, browser, physical GPU and owner results. Retain failed attempts alongside retests. Mark a box only after its expected result is observed.

| Earlier scope | Carry forward |
| --- | --- |
| R01–R07 | M01–M18 replace the VirtualBox topology and retain isolation, capacity and stability checks. |
| R08–R19 | M05–M08 and M16–M23 retain the two roles, storage, routing and controls. |
| R20–R26 | M24–M30 retain interruption, retirement, regression, recovery and performance requirements. |
| R27–R30 | M31–M36 move the owner to Hyper-V and preserve the original guest for recovery. |
| G01–G40, WA01–WA16 and A01–A08 | Preserve the original evidence below. Native physical GPU tests remain separate. Track each displaced connector check against its replacement or documented retirement. |

## Deferred work

After M36, scope AWS separately. Start with data consent, spending controls and model-only storage, then one image worker and later a chat worker using the same packages. No AWS integration, provisioning, billing or transfer of owner content belongs to M01–M36. The dedicated Ubuntu laptop is the final deployment after development and a separate migration rehearsal.

---

# Phase 1 delivery record

[Implementation plan](https://chatgpt.com/space/page_938c1729d5fc8191aba1d12ae52239b2) · [Evidence](CODEX.md) · [Operator guide](docs/operations.md)

The implementation and verification work share one ledger. A service probe cannot pass a browser case. A partial installation is useful for development only.

| Task | Scope | Result |
| --- | --- | --- |
| T01 | Check the host | Passed |
| T02 | Boot Linux | Passed |
| T03 | Prove Docker and CPU compatibility | Passed |
| T04 | Prove the PC boundary | Passed |
| T05 | Prepare the Linux working copy | Passed |
| T06 | Define the services | Passed |
| T07 | Implement `install.sh` | Passed |
| T08 | Separate image actions | Passed |
| T09 | Implement diagnostics and safety checks | Passed |
| T10 | Route traffic | Passed |
| T11 | Bootstrap the owner | Passed |
| T12 | Serve text and vision | Passed |
| T13 | Test the chat loop | Passed in both modes |
| T14 | Replace a model container | Passed in both modes |
| T15 | Process documents locally | Passed in both modes |
| T16 | Separate project and personal memory | Passed in both modes |
| T17 | Require explicit conversation references | Passed in both modes |
| T18 | Restrict retrieval | Passed in both modes |
| T19 | Test manual sync | Passed in both modes |
| T20 | Configure ComfyUI | Passed |
| T21 | Confirm visual understanding | Passed in both modes |
| T22 | Verify a mixed reply | Passed in both modes |
| T23 | Verify an edit and its storage | Passed in both modes |
| T24 | Connect search privately | Passed |
| T25 | Enforce the default | Passed in both modes |
| T26 | Test live results and failures | Passed in both modes |
| T27 | Install a narrow Linux runner | Passed |
| T28 | Create the authenticated Fastify API | Passed |
| T29 | Add three operations | Passed in both modes |
| T30 | Build the React dashboard | Passed |
| T31 | Exercise failure and recovery | Passed in both modes |
| T32 | Lock the release | Passed |
| T33 | Exercise both Compose modes | Passed in both modes |
| T34 | Prove persistent storage | Passed in both modes |
| T35 | Backup and restore | Passed from dev and deployment |
| T36 | Rehearse a failed rollout | Passed on both isolated restores |
| T37 | Follow the operator guide | Passed |
| T38 | Run the complete owner journey | Passed |
| T39 | Record resource use and failure behavior | Passed |
| T40 | Deliver the handover | Passed |

## Acceptance

| ID | Owner journey | Result |
| --- | --- | --- |
| A01 | Private access and sign-in | Pass |
| A02 | Real chat and persistence | Pass |
| A03 | Memory and transcript boundaries | Pass |
| A04 | Files and folder sync | Pass |
| A05 | Visual input and output | Pass |
| A06 | Opt-in web use | Pass |
| A07 | Monitoring and recovery | Pass |
| A08 | Deployment and disaster recovery | Pass |

## Phase 2

The [G01–G40 specification](docs/gpu-and-cpu-processing.md) and [implementation evidence](CODEX.md) track optional GPU processing separately. The Phase 1 results above apply to their recorded releases. Only a native hardware run can establish CUDA acceleration or simultaneous use of two distinct cards.

The checkout is a development candidate. **Verified** identifies a completed repository or guest check of the stated scope. **Partial** identifies a working path with outstanding acceptance. **Hardware required** identifies tests that need a suitable native Ubuntu host. A simulated device is never counted as an accelerator pass.

| ID | Task | Evidence and remaining work |
| --- | --- | --- |
| G01 | CPU baseline | Verified in the guest. Recorded models, browser journeys, CPU time, memory and 18 [benchmark samples](CODEX.md#fixed-cpu-benchmark) across six workloads. |
| G02 | Configuration | Verified. Per-role processor, UUID and location with the existing model selection. |
| G03 | Compatibility | Verified. Legacy manifests resolve to local CPU with the original environment. |
| G04 | Detection | Partial. Tested inventory parsing, absent drivers and optional readings. Check Linux telemetry on NVIDIA hardware. |
| G05 | Allocation | Verified in controlled tests across all three modes, including missing records and duplicate UUIDs. |
| G06 | Validation | Verified. Both absent-device changes were refused on the live CPU fixture without disturbing either provider. |
| G07 | CUDA llama.cpp | Verified. Pinned build, offline CLI and missing-device rejection. |
| G08 | Accelerated chat | Hardware required. Validate layer execution and sustained decoding on the chosen GPU. |
| G09 | Accelerated vision | Hardware required. Confirm projector work on that same card. |
| G10 | CUDA ComfyUI | Verified packaging. Built both variants, loaded the [full CUDA image](CODEX.md#cuda-image-export-and-import), checked all 11 layers, offline startup and GPU-only rejection without a driver. |
| G11 | Generation | Partial. Real CPU worker generation verified. Repeat on CUDA. |
| G12 | Editing | Partial. Verified CPU source selection, versions, captions and masked colour changes. SD-Turbo missed a collar and the unguided circle colour. Repeat on CUDA. |
| G13 | Device isolation | Partial. Single-UUID reservations validated. Check actual visibility in each NVIDIA container. |
| G14 | Compose | Verified. All four configurations resolved in both modes with independent workers. |
| G15 | Image versions | Verified in code and tests. CPU and CUDA use separate receipts and prepared, current and previous references. |
| G16 | Switching | Partial. Both CPU providers moved to independent workers and back. Paired model changes preserved placement and all data fingerprints. GPU moves remain. |
| G17 | Active jobs | Verified on CPU. Busy slots, an active image job, transfers and an open WebSocket blocked removal. |
| G18 | Manual recovery | Partial. Verified automatic rollback, the interrupted image replacement journal and manual recovery. Tested CPU completion logic with a simulated missing card. Repeat with hardware. |
| G19 | Reassignment | Partial. Stop confirmation and exclusive ownership tested. Verify one physical card moving between roles. |
| G20 | Startup | Partial. Boot tests cover identity and a missing card. Cold host reboot remains open. |
| G21 | Reporting | Verified. Status reports selection, effective processor, readiness and failure cause. |
| G22 | Telemetry | Partial. Simulated GPU, memory, load and temperature display. Physical readings remain open. |
| G23 | Fault detection | Partial. Absent device, low memory and execution mismatch checks. Rehearse real CUDA loss and exhaustion. |
| G24 | Dashboard | Verified. Live CPU and simulated GPU displays, outage and mobile layouts. |
| G25 | Permissions | Verified. Separate login and real one-hour expiry, four restart targets, duplicate rejection, safe retries and no browser processor controls. |
| G26 | Packaging | Verified. Two standalone worker projects on the same engine. |
| G27 | Compatibility | Verified on CPU. Provider capabilities, weight mounts, model identity and workflow contract checked. |
| G28 | Private routing | Verified. Mutual TLS, denied credentials, bounded routes and no published provider ports. |
| G29 | Chat worker | Verified on CPU. Streaming, vision, native tool use and connection failure handling. |
| G30 | Image worker | Verified on CPU. Upload, generation, WebSocket, queue history, download, saved edits and captions. The model's visual miss is recorded separately. |
| G31 | Worker data | Verified. Read-only mounts, bounded temporary storage, disabled worker logs and isolated networks. |
| G32 | Failure simulation | Verified on CPU. Gateway pause, timeout, disconnection, recovery, worker replacement and one uncertain job completed with no replay. |
| G33 | Repository checks | Verified. Linux source, ShellCheck, 67 Python and eight TypeScript tests, production builds, eight combinations and 16 independent worker definitions. |
| G34 | CPU acceptance | Partial. Verified synthetic browser journeys, project and transcript boundaries, offline use, web consent, all four recovery actions, runner outage and restored content. Native installation and cold reboot remain open. |
| G35 | One GPU | Hardware required. Test both hybrid selections and exclusive manual transfer. |
| G36 | Two GPUs | Hardware required. Confirm concurrent inference on separate physical devices. |
| G37 | Failure recovery | Partial. Guest and simulated cases cover the software behavior. Verify physical failures and restart. |
| G38 | Backup and restore | Verified with private CPU workers. Refused without explicit consent, restored on local CPU with matching data and no inherited worker keys or claims. Repeat from GPU hardware. |
| G39 | Performance | Partial. Completed 15 fixed-input CPU samples and three matching guided edits. Repeat the baseline and measure acceleration on the same native hardware. |
| G40 | Documentation | Updated the specification, architecture, runbook, inventory, test instructions and evidence. Append hardware results before release. |

## Windows GPU image worker

[Approved plan](https://chatgpt.com/space/page_869be1cd65408191a334224872b14d6d) · [Acceptance and rollback](https://chatgpt.com/space/page_24b4d16c12ec8191afe8e658cc09ab78) · [Operating procedure](docs/operations.md#windows-image-processing) · [Trial evidence](CODEX.md)

These rows track the Windows candidate independently of the original CPU deployment and native Linux GPU track. A passed synthetic check is limited to the behavior it exercised. Windows GPU acceptance and promotion require separate physical evidence.

| Work | Observed result |
| --- | --- |
| W01 · Baseline | Passed. Verified matching Ubuntu source, trusted release, recorded containers, current routes and storage identity. |
| W02 · Isolation | Passed for the trial. Dedicated project, test accounts, state and networks on the running VM. No independent cold boot yet. |
| W03 · Capacity | Passed the device probe. One matching RTX 3070 Ti via the Windows container CUDA driver. The first build attempt encountered memory pressure. |
| W04 · Transport | Passed with synthetic HTTPS, WebSocket, concurrent 2 MiB upload, restricted token and unpaired denial. |
| W05 · Acceleration | Blocked. CUDA image built and verified. Docker Desktop import stopped at 712 MiB of Windows commit headroom. No physical image job ran. |
| W06 · Worker isolation | Implemented. Windows Compose validation and restricted mount probe passed. |
| W07 · Gateway | Implemented. Six isolated synthetic tests passed, including workflow checks and protected transfer. |
| W08 · Pairing | Issuance and acceptance passed. Retirement is implemented. A full rotation and expired-certificate exercise remain open. |
| W09 · Connector and relay | Passed on the synthetic VM project. Separate identities, fixed endpoints and signed receipt delivery. |
| W10 · Controls | Windows preparation, status, start, stop and reconciliation implemented. No remote restart. |
| W11 · Selection | Passed synthetic validation. The image role alone accepts an external Windows CUDA assignment. |
| W12 · Service identity | The lab verified six local application containers and one external logical image service. |
| W13 · Routing | Passed with a simulated peer. Six other container IDs and start times stayed unchanged. |
| W14 · Persistence | Implemented. Synthetic admission, saved file, ownership and digest tests passed. |
| W15 · Unknown outcomes | Implemented. Retained uncertain work, no automatic replay, authenticated recovery and lost-receipt tests passed. |
| W16 · Switching | Simulated wrong contract refused before mutation. Recovery tests passed in isolation. Live cut-point drills remain open. |
| W17 · CPU recovery | Passed on the lab with a disconnected simulated worker. CPU persisted across reconnect and the GPU remained reserved. |
| W18 · Release | The lab verified the Windows signature once, rejected replay and preserved reservations on invalid evidence. Physical abrupt shutdown remains open. |
| W19 · Health | Ready, busy, wrong run, out of memory and disconnected simulation passed. The CPU browser journey encountered a transient provider outage. |
| W20 · Permissions | Browser and runner checks passed for simulated Windows images including manual refresh, polling, direct and stale denial, replay and local CPU restart confirmation. |
| W21 · Backup | Offline synthetic external backup, decryption and integrity checks passed. No live keys, run, claim or assignment files transferred. |
| W22 · Restore | Blocked pending a fresh isolated restore and full data comparison. Existing restore remains parked. |
| W23 · Validation | Source, shell, Python, Compose, production builds, PowerShell and gateway checks performed. See evidence by package revision. |
| W24 · Browser journeys | Partial. Access, temporary chat and Operations passed. CPU image browser timeout observed. Repeat WebUI isolation, transcripts, tools and web consent on both paths. |
| W25 · Faults | Synthetic cases exercised. Physical fault, reboot and interrupted promotion drills remain open. |
| W26 · Benchmark | Separate Windows benchmark and comparison tools implemented and tested with synthetic receipts. |
| W27 · Timings | Blocked pending matched cold and warm runs on both paths. No performance claim. |
| W28 · Upgrade | Later synthetic Phase 2 lab updated on CPU. Clean Phase 1 upgrade rehearsal remains open. |
| W29 · Reversal | Manual CPU recovery verified. Full software rollback preserving newer writes remains open. |
| W30 · Release decision | Blocked. Incomplete acceptance evidence and a failed CPU browser deadline. |
| W31–W34 · Owner backup, deployment, activation and verification | Blocked by W30. The owner installation remains on its existing CPU release. |
| W35 · Handover | Operating guide, evidence, test instructions and inventory updated. Final commissioning evidence remains open. |

### Windows acceptance decision on 28 December 2026

All rows refer to the [Windows acceptance protocol](https://chatgpt.com/space/page_24b4d16c12ec8191afe8e658cc09ab78). A blocked row may include passing individual observations. See [the implementation record](CODEX.md) for the separate checkout, lab, host and owner release identities.

| Check | Decision | Evidence and outstanding work |
| --- | --- | --- |
| WA01 CPU independence | Blocked | CPU readiness and saved generation observed. Repeat independent cold boot, vision and editing with the connector and Docker Desktop stopped. |
| WA02 Windows GPU | Blocked | Physical card matched in a Docker probe. The image import was interrupted before any physical job. Require job-specific CUDA traces for generation and editing plus a mismatched device test. |
| WA03 Network boundary | Blocked | Restricted connector, loopback relay, private routes and anonymous refusal observed. Complete the negative certificate, installation and listener matrix on the physical worker. |
| WA04 Restrictions | Blocked | Synthetic gateway denial, concurrent HTTPS and WebSocket checks passed. Exercise the full rotation, expiry, revocation and workflow matrix. |
| WA05 Privacy | Blocked | Isolated storage and backup exclusions tested. Complete marker review across physical worker logs and saved results after clean shutdown. |
| WA06 Generation | Failed | CPU browser deadline expired under load. One saved image and caption later reopened with matching bytes. Repeat within deadline on both processors across a worker restart. |
| WA07 Edits | Blocked | Synthetic gateway edits passed. Verify both edit paths, source selection, preservation, ambiguity, recolouring, captions and empty worker storage in the browser. |
| WA08 Assistant | Blocked | Access and temporary chat passed. Offline installed-image policy exercises passed. Full browser isolation, transcript, tools, retrieval, vision and consent checks are outstanding on both paths. |
| WA09 Health | Failed | Simulated external faults and dashboard refresh passed. Repeated CPU provider probe timeouts occurred during transfer. Recheck under controlled load including actual GPU telemetry. |
| WA10 Recovery permissions | Blocked | Real Operations and runner refused stale, bulk and direct actions with a simulated external worker. Complete physical and all local recovery cases. |
| WA11 Incomplete work | Blocked | Synthetic lost acknowledgement, retained work and delayed submission covered. Complete all physical transfer and save interruptions. |
| WA12 CPU recovery | Blocked | Offline CPU selection and reconnection passed with the simulation. Reboot, conflicting ownership and full post-switch image journeys remain open. |
| WA13 Release proof | Blocked | Signed stop and duplicate proof passed with the simulation. Exercise abrupt Docker exit and replay against a later physical run. |
| WA14 Interrupted switch | Blocked | Wrong contract rejected without mutation. Complete live interruption and recovery on both sides of route publication. |
| WA15 Backup and restore | Blocked | Verified encrypted archive for offline simulated selection. Fresh isolated CPU restore, fingerprints and original ownership comparison remain open. |
| WA16 Upgrade and reversal | Blocked | Rehearse a clean Phase 1 upgrade, subsequent writes and full software reversal on an independent copy. |

No matched performance comparison or owner promotion. Resume with capacity and stability checks in isolation. Retain the existing parked restore and keep GPU activation manual.

## Revised Docker GPU and S3 candidate

See [the plan](https://chatgpt.com/space/page_e6291fed0f98819193b3fa6adab627d8), [Docker setup](docker/README.md) and [acceptance procedure](tests/README.md#two-worker-acceptance). The earlier Windows connector, signed shutdown and relay exercises apply to the old installation. The new Compose path uses none of those processes. The original acceptance evidence and retained recovery assets stay separate.

| Tasks | Implemented or verified | Outstanding for acceptance |
| --- | --- | --- |
| R01–R04 | Owner and lab identity, capacity and mapping checks. Fixed the conflicting browser ports. | Windows commit headroom was insufficient at the last lab preflight. Recheck before boot. CPU-only cold boot and browser deadline retests remain open. |
| R05–R07 | One- or two-adapter validation, pinned HTTPS routes, isolated real Traefik test with synthetic mTLS peers. | Configure the separate guest and dedicated subnet. Verify firewall, negative network checks and reboot on the host. |
| R08–R11 | Docker build definitions, private storage, TLS provisioning, one-time import, read-only loaders, persistent caches. Windows verified 7,163,624,432 bytes of model data and both caches with storage offline. | Verify cold and offline starts using clean standard worker builds with the acceptance guest. |
| R12–R15 | Both [Windows trial workers](CODEX.md#windows-gpu-and-storage-trial) made concurrent progress on one RTX 3070 Ti with per-request CUDA evidence. | Repeat through the guest with standard images. Review visual quality and resource pressure. |
| R16–R19 | Shared switch transaction, two independent processor controls, authenticated selection, history, standby health and reboot configuration. | Verify all four combinations, conflicting selections, offline CPU recovery and reboot through both live controls. |
| R20–R25 | Synthetic work fences, release, backup and persistence checks. Separate network and identity validation. | Real interruptions, full browser suite, fresh install, upgrade, isolated restore, reversal and retirement of legacy dependencies after proof. |
| R26–R30 | Matched performance comparison and handover instructions prepared. | Each image workflow must beat its CPU warm median. No matched speed comparison, promotion, owner network change or legacy file deletion. |

Keep the owner on CPU until all required checks pass on the same candidate. A successful functional trial cannot waive the three image timing requirements.
