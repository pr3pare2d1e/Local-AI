# Cleanup inventory

This is the M04 review of the [M03 baseline](../CODEX.md#m03-pre-cleanup-baseline). The private evidence file `m04-map.json` records each of the 215 paths, Python imports and references to the old host. The classifications below apply to that snapshot. Keep matching recovery packages for older backups. A historic file name in this inventory does not mean the file is still shipped.

## What to keep

Apply the following rows in order. The first matching row determines the disposition.

| Disposition | Baseline files | Reason |
| --- | --- | --- |
| Removable, 1 | `windows/worker/policy.py` | Its 73 lines differ from [the worker policy](../docker/gpu/policy.py) only in a description and one error string. M05 updates its consumers before removing the copy. |
| Host-specific, 5 | `windows/verify.ps1`, `windows/test-capacity.ps1`, `windows/worker/capacity.ps1`, `tests/integration/lab-readiness.ps1`, `tests/integration/windows-resources.ps1` | Keep the capacity, process ownership, measurement and configuration checks. Replace the VirtualBox queries and legacy render with checks of the selected host, VM and worker definitions. |
| Recovery-only, 21 | All other `windows/` files, `scripts/relay/`, `scripts/lib/pairing.py`, `scripts/lib/windows_worker.py`, `scripts/test/windows_worker.py`, `tests/integration/windows-peer.py` and `docs/windows-transport.md` | Retain pairing, signed stop proof, the image connector, its gateway and tests until M25. Move the shared policy, metrics and ownership checks first. Preserve these tools with their matching releases after retirement. |
| Shared, 188 | Every other M03 source entry | Retain the application, model manifests, local image and text engines, portable workers, storage, controls, release and recovery code, documentation and test cases. Remove obsolete branches from mixed files only after the replacement checks below pass. |

## Runtime dependencies

| Path | Consumers and constraints |
| --- | --- |
| Release and restore | [source.py](../scripts/lib/source.py) packages [sources.list](../sources.list). The six stack commands call `stack.py`. Backup, restore and model changes call `maintenance.py`. `core.py` validates installation metadata and creates release snapshots. Restore compares the recorded manifest, runtime files and workflow hashes with trusted local source. Preserve older archives with their exact source. |
| CPU and local GPU | `Project` resolves base Compose plus dev or deploy, local CUDA overlays and generated environment. `compute.py` checks devices, memory, owner claims and rendered definitions. `workers.py` also generates independent local workers and uses `docker/worker/nginx.conf.in`. Local workers are independent of the Windows connector. |
| Routing | `core.render_routes` reads `docker/traefik/routes.json`. `Project.private_routes` applies local, portable or paired worker overrides and writes the private `routes/services.yml`. Regenerate from source. Preserve provider isolation, blocked routes during switches and the separate Operations login. |
| Boot and controls | `Project.install_runner` renders the per-mode accelerator, runner and selector units. They start `boot.py` and two restricted `runner.py` processes from the trusted release. The browser and terminal converge on `processor.py`. Preserve revision checks, locks, audit, exact local restart permissions and remote restart denial. The system-wide image relay has its own installer and service. |
| Portable workers | `docker/compose.gpu.yml` builds role engines and a shared gateway from `docker/gpu/Dockerfile`. The Docker ignore file, worker contract in `workers.py`, policies, workflows, observers and model digests must agree. Keep the read-only loader, separate importer and local storage tests. |
| Image work | `job_gate.py`, WebUI job tracking, the gateway and selector coordinate admission, run IDs, verified saves, receipts and interrupted jobs. Keep outstanding assignments and journals across route changes. Neither a stale heartbeat nor a timeout establishes a release. |
| Earlier transport | `windows/worker/worker.ps1` hashes and stages inputs for its Compose mounts. Pairing, connector, relay, stop signature and reservation registry belong together. `remote.py` currently reads common validation through this path. Separate it in M05 without weakening ownership checks. |

## Replacement tests

| Earlier dependency or assumption | Coverage required before retirement |
| --- | --- |
| Duplicated request policy and the second import path in benchmark tests | M05 runs the portable and paired gateway suites on the same source, the workflow and mask tests, launcher staging checks and the matched benchmark tests. Exercise denied requests, run boundaries and save acknowledgement. |
| DMI, adapter count, NAT address, caller-supplied browser port | M06 checks native defaults, forbidden binds, exact old manifests, restore and source equality. M11–M12 prove fresh Ubuntu deployment and restart without VirtualBox. |
| One adapter, host and shared device for both portable roles | M07 checks one and two synthetic hosts, missing roles, swapped identities, wrong TLS names, GPU claims across stopped modes and stale runs. M16 tests both mTLS routes through the Windows host. M21–M24 require request-specific execution evidence. |
| Fixed VM name, forwarded port and dev-mode exemptions in lab scripts | M08 uses a dedicated lab identity, VM, installation, volume and origins for readiness, sampling, CPU and GPU trials, interruptions, parking, persistence, benchmarks and browser fixtures. Exercise wrong and stale targets before any mutation. M17–M18 repeat access and load cases. |
| Windows simulation, old gateway, paired command channel and release signatures | Preserve the useful negative cases in the portable gateway, route, selector, interruption and hardware suites. M24 must demonstrate no replay and no release on timeout. M25 must account for every trust record, pending save and signed stop before removing recovery code. |
| Mixed benchmark and browser cases, legacy commands in tests and guides | Keep the matched workloads, saved bytes, time limits, separate processor controls and denial cases. M26 compares the inventory and packaged links. M27–M30 repeat acceptance, timing, restoration and reversal on the frozen source. |
