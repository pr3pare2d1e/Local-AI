# How to reproduce the acceptance tests

Follow [the operator guide](../docs/operations.md) for VM setup, installation and backups. Use **a dedicated test installation with no personal data**. These tests create synthetic memories, folders, chats, images and public search requests. Some deliberately interrupt a service. Keep the installed personal deployment out of the exercises.

## Environment

- Ubuntu runs the project and all Docker operations. From the verified guest working copy, run `sudo ./scripts/test/verify.sh`. This checks LF source digests and modes when the manifest is present, ShellCheck, Python, Compose, TypeScript, frontend and backend production builds. Run `sudo ./scripts/check.sh --mode dev` before a development exercise.
- On the Windows PC use Chrome and Node.js with Playwright. Keep the whole `tests` directory in a private copy and run `npm ci --ignore-scripts --no-audit --no-fund` in `tests/e2e` with its lockfile. Alternatively use an existing Playwright installation in `NODE_PATH`. Each invocation of `node <name>.cjs` starts a temporary browser profile.
- Follow [lab registration](lab.md) before running a live exercise. Set `LOCALAI_LAB` to the private lab directory, `LOCALAI_MODE` to the registered mode, `LOCALAI_BROWSER` to Chrome's absolute executable path, `LOCALAI_CREDENTIALS` to a private file containing only synthetic credentials and `LOCALAI_EVIDENCE` to a protected absolute directory. Use a separate evidence folder per target. Unset `LOCALAI_TEST_PORT` and `LOCALAI_HANDOVER` for all lab exercises.
- Use native guest loopback for local CPU tests. Windows browser tests begin after the two private HTTPS origins are configured and verified. Check each mode separately, including the restore, and repeat the identity check after reboot. A mode name alone cannot authorize a test.

## Phase 2 processor acceptance

Use a dedicated synthetic installation. Follow [Choosing processors](../docs/operations.md#choosing-processors) to stage the images. Work from the verified Ubuntu copy. Keep a separate facts file for each release and host. The hardware matrix and outstanding acceptance gates are in the [Phase 2 specification](../docs/gpu-and-cpu-processing.md).

### Repository, CPU and private workers

1. Run `sudo ./scripts/test/verify.sh`. It validates the CPU defaults, four combinations in each Compose mode and the two private worker definitions for each combination. The UUIDs in the rendering tests are synthetic. Tests for allocation loss, unavailable devices, insufficient VRAM, unexpected processor use, blocked transfers, rollout failure, boot and interruption use controlled substitutes.
2. Check the old CPU installation with `check.sh`. Compare the previous manifest, volume identity and container start times. On a lab with no GPU, try each `set` with an absent, well-formed GPU UUID. Verify rejection before the route, container, volumes or claims change. Check that `processor.sh list` still handles a missing `nvidia-smi`.
3. Run the browser scenarios below. Include `node processing.cjs` after `operations.cjs`. It authenticates to the real lab, then renders simulated two-card data and a single outage only in that page. Check the screenshots on desktop and narrow layouts. Set `LOCALAI_DIAGRAM=synthetic` to use a generated architecture diagram.
4. After creating synthetic data, use `persistence.py record` as described below. Prepare both CPU workers with `--location worker`. Move one role at a time. After each switch use `persistence.py text-processor` or `persistence.py image-processor` with the same mode and lab flag. The test expects only the selected container to change, and checks the model, embeddings, credentials, WebUI volume, uploaded files and saved content. Repeat when moving back to local processing.
5. With both workers selected, run the commands below. Keep all browsers idle for the last three commands. Verify a real streamed answer, native function, vision, generation, source upload, saved-image edit, colour change, caption, WebSocket, result download and draft during outage. Check `images.py` before any worker restart. The worker uses temporary storage.

```bash
sudo python3 -IB tests/integration/release.py --mode dev
sudo python3 -IB tests/integration/providers.py --mode dev --text
sudo python3 -IB tests/integration/worker-check.py --mode dev --dedicated-lab --interrupt --uncertain
sudo python3 -IB tests/integration/switch-check.py --mode dev --dedicated-lab llama-cpp
sudo python3 -IB tests/integration/switch-check.py --mode dev --dedicated-lab comfyui --interrupt
```

The worker drill checks internal peer membership, TLS without a client identity and with the wrong identity, a denied path, a paused and then stopped ingress, and a live WebSocket. It deliberately loses the response to **one** synthetic image submission, recovers the gateway and checks the original queue and history. Never automatically submit that job again. The switch drill injects a failure after the replacement starts and before its route opens. The interruption variant verifies that ordinary mutations are blocked, then uses the public terminal recovery command. Run both on CPU with both images prepared. If interrupted unexpectedly follow the recovery instructions before repeating.

### Native hardware and comparison

Repeat the functional tests on native Ubuntu with no NVIDIA packages, with one card in each hybrid mode, then with two cards. Keep the same release, models, private worker locations, thread settings and prompts. With one card try to assign it to the second role before release. Expect refusal. Check exclusivity from another mode too. Switch the first role back to CPU, verify cessation and the allocation file, then give that card to the second role. Verify the full UUID and only one visible device inside each GPU container. Check the model and matching projector arguments and NVIDIA compute process memory during both chat and vision. Confirm CUDA in ComfyUI device statistics and exercise the actual generation and editing workflows. Capture the local status JSON without prompts.

On a dedicated hardware lab, record the selection before a clean boot and verify `persistence.py reboot`, `check.sh` and both device identities afterward. Rehearse a boot without one assigned card. Confirm that only the corresponding role is unavailable, no other card was selected and the reservation survived. Test controlled low-memory rejection, an interrupted job, explicit CPU recovery and repatriation of the card. Leave the original owner's VM and GPU drivers alone.

Run each measurement on an idle synthetic installation. Use one output file per configuration in a protected directory outside the project. The following example measures the CPU baseline. Repeat after each processor change, changing the filename. Avoid other maintenance and jobs while recording.

```bash
umask 077
sudo python3 -IB tests/integration/benchmark.py --mode dev --dedicated-lab --cold --samples 3 > "$HOME/cpu.jsonl"
python3 -IB tests/integration/compare.py --summary "$HOME/cpu.jsonl"
python3 -IB tests/integration/compare.py "$HOME/cpu.jsonl" "$HOME/accelerated.jsonl"
```

The benchmark restarts only the roles under test when `--cold` is set. A cold process may still have warm host filesystem caches. The first sample without a restart is marked initial. Later samples are warm. Use `--cases chat vision` or `--cases generate edit recolor` for a focused run. The `edit` and `recolor` cases use the same red circle, blue-circle instruction and seed. The former uses generic image-to-image diffusion. The latter adds the existing WebUI foreground mask. Inspect the actual colours in each case before assessing quality.

The combined case submits a chat and an image concurrently. A full three-sample run has 18 timing records. Samples include first content token, generated tokens, end-to-end throughput, provider decode speed when returned, total latency, container CPU time, memory including file cache and whole-card telemetry. GPU samples additionally require memory attributed to the selected provider process. Resource samples are lower bounds.

Add `--save-samples` to retain only the synthetic replies and final PNGs for quality checks. After each timed sample the harness writes these files privately under a fresh `benchmark-*` directory in the lab installation state. The path is reported on stderr. These files are outside the source, backups and worker. Without that flag the harness stores no output content.

Use `--summary` to review one file. Ready time includes the restart and health check. A dash means that a metric was unavailable or inapplicable. The comparison requires the same release, installation, input fingerprint and locations. Include cold and warm measurements of each accelerated role. Each combined sample must include valid durations for both roles and evidence that the requests overlapped, even on hybrid installations. Simultaneous requests alone do not prove simultaneous GPU execution. A focused run alone cannot establish acceptance. Require faster median completion on each accelerated workload and review the actual answers and images for quality.

Confirm activity during the dedicated runs. Where supported, [NVIDIA process monitoring](https://docs.nvidia.com/deploy/nvidia-smi/index.html#process-monitoring) can show the provider PID and utilization over time. Match the PID to the provider using `sudo docker top` and the device to the assigned UUID using `nvidia-smi`. Keep observations private. Process memory on its own cannot establish that every layer or the projector executed on the card. Record the layer and projector offload evidence separately.

Finally create an encrypted backup from an installation with worker or GPU settings. Check that restoring without `--local-cpu` is rejected without creating the destination. Repeat with that flag, the original protected credentials and the exact matching release on a CPU installation. Verify private data fingerprints and the browser journeys. Confirm both restored roles use local CPU and the original GPU claims are unchanged.

## Two-worker acceptance

Run the [Docker setup](../docker/README.md) on a registered, disposable Hyper-V deployment. Confirm the machine, disk, release, volume and exact origin pair with [lab readiness](lab.md). Refuse any owner target. Leave room for all running VMs, Docker and host overhead before booting a second guest.

1. On an isolated source copy run `sudo ./scripts/test/verify.sh`. Pass the verified local ComfyUI image ID to `sudo python3 -IB scripts/test/private_routes.py "$image_id"` and `sudo ./scripts/test/windows_gateway.sh "$image_id"`. These tests use disposable disconnected containers and synthetic TLS peers. Run the offline policy checks on the new WebUI build, then repeat the live browser suite for project isolation, transcripts, tools, web consent, image versions and saved bytes on the lab guest.
2. Prove CPU chat, vision, generation, editing, caption storage and repeated health after a cold boot with the Windows workers stopped. Recheck the earlier browser timeout under quiet conditions. Never mix image measurements with bulk transfers. Record failures separately even when late results persist.
3. Rehearse the network on the disposable guest. Confirm the original default route, web sites and SSH after boot. Check certificate failure, switched roles, firewall boundaries, wrong subnet and extra default routes. Verify both caches from empty, offline after restart, corrupt and after recovery. Keep storage and raw engines private. An ordinary status poll must never create a job.
4. Select GPU for images only. Run the following commands in Ubuntu after setup or a change. Review the saved synthetic outputs as well as the receipts. Run a single case at a time. For the second group first select the text GPU. Each overlap test requires successful results and increasing request-specific GPU counts for **both** workers in the common interval. Failure to observe progress leaves that test unproved.

```bash
sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab generate
sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab edit
sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab recolor

sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab chat
sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab vision
sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab chat-generate
sudo python3 -IB tests/integration/gpu_trial.py --dedicated-lab vision-edit
```

5. Exercise all four CPU/GPU combinations from Operations and Ubuntu. Check busy work, confirmation expiry, conflicting choices, reconnect, a lost response and recovery without replay. Prove manual CPU selection with each corresponding worker offline, retention after reboot and unchanged data. Check local recovery controls and denial of all remote restarts. Use `tests/integration/release.py` and the audit history to reconcile the exact build and selections.
6. With chat fixed on CPU, collect matching `windows-benchmark.py` trials from three independent cold processes per path and case. Include `generate`, `edit`, `recolor` and `combined`. The operator restarts the Windows image engine and gateway between cold runs. Keep the verified cache. Run `sudo python3 -IB tests/integration/windows-benchmark.py --mode deploy --dedicated-lab --case generate --warm 1` once per cold process with the appropriate case. Append JSON lines to separate private CPU and GPU files. Run `python3 -IB tests/integration/windows-compare.py "$cpu" "$gpu"`. Each of the first three warm GPU medians must be strictly lower than its CPU median. Timing includes transfer, retrieval and verified guest storage. Exclude warm-ups, report startup separately and reject missing, failed or incompatible samples.
7. Before release, restore the encrypted archive on a separate target, rehearse reversal and prove post-upgrade writes survive. Review browser saves, quality, capacity, network, rollback and hardware proof on the exact candidate. A repository pass alone cannot authorize deployment. Retire the old connector and lab assets only after the new path and preserved rollback package are verified.

### Earlier Windows image worker acceptance

The connector-specific steps below are retained for legacy releases. Use the two-worker procedure above for the new Docker project.

For physical trials record host capacity alongside the Ubuntu measurements. With private HTTPS ready, run `.\tests\integration\windows-resources.ps1 -Directory $evidence -Lab $lab -Mode deploy -Samples 180` from the checkout using protected directories. Pause on any error, including heartbeat loss, repeated dashboard failure or low capacity. The sampler cannot stop inference or restart a machine. Unsupported GPU measurements are blank.

Run `.\windows\verify.ps1` from the checkout in PowerShell 7.2 or newer. In Ubuntu run `sudo ./scripts/test/windows_gateway.sh "$image_id"` with the verified local ComfyUI image ID. This runs an isolated HTTPS gateway against a synthetic provider without any published port. It checks roles, workflow restrictions, concurrent progress and upload, save acknowledgement, cancellation, drain and an interrupted submission. It does not exercise CUDA.

For the first physical test only, use a new, unassigned Windows run, connected to the isolated lab on CPU. With its 32-character run identifier from Windows, run `sudo python3 -IB windows/worker/trial.py --mode deploy --dedicated-lab --run "$run" --with-cpu-chat` in the lab working copy. Only this test bypasses the normal route selection for the initial hardware check. It performs real generation and editing over the paired link. Inspect the private output, job-correlated CUDA evidence and reported overlap. Never use a previously exercised process as a cold benchmark run.

Keep the retired pairing exercises with their matching tools and the old [transport guide](../docs/windows-transport.md). Do not connect that relay to the new lab. Record UTC time, VM, release, selection, test case, result and unresolved errors outside the checkout.

**Simulated checks.** Run `sudo ./scripts/test/verify.sh` in Ubuntu. The image journal, Windows worker and benchmark tests use synthetic records. The optional `tests/integration/windows-peer.py` exercises paired health responses only. Label those runs **simulated** even when the dashboard and connector are real. Check wrong identity, wrong run, incompatible workflow, stale health, busy, unavailable and out-of-memory states. Stop the peer before starting a physical worker.

**Browser checks.** For the historical connector only, use the environment documented by its original release. Set `LOCALAI_CASE` to one row at a time and run `node windows.cjs` in the private browser harness. The script observes the prepared state and records the variant in `runs.jsonl`.

| Case | Prepare separately | Expect |
| --- | --- | --- |
| `windows-ready` | Select the paired worker in Ubuntu | Seven ready services, GPU readings and Windows-managed images |
| `windows-outage` | Disconnect the idle worker while selected | Only images degrade, with no active GPU reading |
| `cpu-pending` | Manually select local CPU while disconnected | Seven ready services, pending Windows release and cancellable CPU restart |

Check manual health and automatic refresh. Both external cases require no image restart button, bulk rejection, authenticated restart denial and an audit entry. The stale confirmation uses a simulated old CPU view in one tab and a real authenticated POST. Keep the selection fixed while the script runs. Clear `LOCALAI_CASE` afterward.

Run `sudo ./scripts/test/webui_policy.sh "$webui_image_id"` against the verified local Open WebUI image. This supplemental test runs the installed folder, transcript, tool and web permission code with synthetic inputs and no network or mounted data. It cannot verify a live consent dialog, retrieval results or application persistence.

**Physical GPU checks.** Repeat WA08 after every WebUI change on both local CPU and physical Windows GPU. Run browser rows 1–7 below, including temporary chat, the memory and transcript variants, all project isolation cases, tools and all web-consent variants. Exercise the follow-up image cases too. Match each saved file and input digest to its exact worker request and prompt ID. The guest-local `images.py` history check applies only to local ComfyUI. Review visible quality and captions separately.

Interrupt a synthetic edit before submission, after acceptance, during transfer and before save confirmation. Verify that a confirmed rejection permits CPU selection, while an uncertain job blocks switching until reconciliation on the original run. Never replay a prompt. Check the original and draft survive. Reconnect after idle CPU recovery and verify no automatic switch. Test stale and duplicate stop confirmations, reboot, encrypted restore to local CPU and rollback separately.

**Physical timing.** Use a quiet lab with CPU chat throughout. Create a fresh private directory and run the function once per cold process. The CPU path restarts VM ComfyUI. For Windows, start and assign a fresh worker manually for each invocation, then drain and stop it locally before the next. No guest command restarts Windows.

```bash
umask 077
results=$(mktemp -d "$HOME/windows-trials.XXXXXXXX")
trial() {
  sudo python3 -IB tests/integration/windows-benchmark.py --mode deploy --dedicated-lab \
    --case "$1" --warm 1 >> "$results/$2.jsonl"
}
trial generate cpu
# After selecting a fresh physical worker
trial generate windows
```

Collect three independent invocations of **each** of `generate`, `edit`, `recolor` and `combined` per path. Each writes cold, warm-up and warm JSONL rows. Preserve failed rows and investigate before a fresh series. Compare complete files with `python3 -IB tests/integration/windows-compare.py "$results/cpu.jsonl" "$results/windows.jsonl"`. Keep the native same-location comparator separate.

The timed private route includes upload, retrieval and verified lab file storage. Inspect the private sample folder printed on stderr. Require matching release and inputs, job-specific CUDA work, verified overlapping CPU chat and faster warm medians for all three image workflows. Review startup separately. Record host commit, RAM, disk and guest heartbeat alongside sampled peaks. Treat unsupported readings as unknown. Stop on heartbeat loss, repeated timeouts, low storage, unsafe exposure or unverified GPU execution.

## Windows browser checks

The old reference release has a separate, explicit handover path with `LOCALAI_HANDOVER=legacy-owner` and `LOCALAI_TEST_PORT=80`. Only `access.cjs`, `operations.cjs` and `chat.cjs` with `LOCALAI_CASE=temporary` for chat are allowed there. Do not set any lab variables on that path. Use the registered synthetic guest for all qualification work.

For a quick handover check on a newly provisioned, empty account, set `LOCALAI_CASE=temporary` for one invocation of `node chat.cjs`. This optional test uses the native temporary chat toggle. It permits one streamed local completion with search and generation off, blocks saved chat, file, folder, knowledge and memory requests that would write data, and checks the four expected cities on the matching response. Only timings and the result go in the browser record. A separate database check in the VM verified the empty owner tables at handover. Clear the variable afterward. The full saved-chat journey below still needs its own isolated account.

| Order | Script | Required setup and expected observations |
| --- | --- | --- |
| 1 | `access.cjs`, `operations.cjs` | One local model. Registration denied. Private and unknown hosts refused. An actual chat cookie cannot authorize operations. Invalid requests and cancelled confirmations leave the audit and service start times unchanged. |
| 2 | `chat.cjs`, `tool.cjs` | A streamed chat, Socket.IO upgrade, reopened follow-up and local timestamp tool. The chat checkpoint is used later. |
| 3 | `reference.cjs` | A new chat cannot see the orchard fact until the operator selects its original transcript. Repeat with `LOCALAI_MEMORY_WRITE=1` for one explicit native addition and removal. |
| 4 | `vision.cjs` | First use its generated control. Repeat with `LOCALAI_DIAGRAM` pointing to the owner's supplied architecture PNG. Both files are uploaded under a neutral name. The model must identify the router and search engine without any image generation job. |
| 5 | `knowledge.cjs`, `limits.cjs`, `projects.cjs` | Disconnect the application’s public network for this exercise. Keep its internal chat network. The tests create a different temporary directory for each run, check a manual sync and its retry, verify saved source passages and isolate project and account memory. Restore public connectivity afterward. |
| 6 | `images.cjs` | Set `LOCALAI_IMAGE` to `generate` and then `edit`. Require one image plus a text caption on one saved reply, unchanged input SHA-256, the requested visible edit and human review of the screenshot. Use `verify` with ComfyUI down, then `recovery` after restarting it. |
| 7 | `web.cjs` | Run in succession with `LOCALAI_WEB` set to `off`, `guard`, `live` and `outage`. For the last one stop only SearXNG. Require a second chat to remain local. Review the official citation and compare route counts with the opt-out window. |
| 8 | `expiry.cjs` | Allow a full hour without restarting or changing backend code. The old session and action must return 401. A fresh session must succeed without any backend restart. |
| 9 | `reopen.cjs`, `projects.cjs`, `images.cjs` | After reboot or restore, run with `LOCALAI_CASE=chat` and `LOCALAI_CONTINUE=1`, then `LOCALAI_CASE=vision-control`, `LOCALAI_PROJECT_CASES=verify,docs` and `LOCALAI_IMAGE=verify` respectively. Use the original private checkpoints and backed-up logins. |

After the project and memory tests, repeat `reference.cjs` with the new personal preference present. The unreferenced question must acknowledge the missing transcript without guessing a code. The selected reference must supply the target fact. With `LOCALAI_CONTEXT_COMPARE=1` run `reference.cjs` again to verify a new three-turn conversation. A request scoped to this chat omits automatic recall, a mixed request retrieves both facts, and a subsequent lookup of the first message stays scoped.

`projects.cjs` can run in parts. The initial order is `setup,docs,folder,other,empty,none,removed,nested,memories,first,edit,second,personal`. The setup and edit phases write data, so resume only the missing steps. `verify` rereads the persisted entries. The browser uses Open WebUI's own authenticated API to set up test folders and inspect sources and memory. It uses the composer for actual model turns, the native attachment picker and sync flow, and the rendered response for the image checks.

### Follow-up edits in saved chats

Run `images.cjs` repeatedly with the same private evidence directory and test account. Set `LOCALAI_IMAGE` to each case below. Do this only on a dedicated test installation.

1. Run `barnaby` to generate the original. For upgrade coverage, generate it with the previous release. Reopen the same saved conversation on the new one. To exercise independence from the worker, start the test worker with empty working directories and its usual model mount. Preserve the old directories.
2. Run `coat` and then `collar`. The second edit must use the first result. Run `darken` to explicitly return to the original golden dog. The browser leaves **Image** off, checks for zero client uploads, and reloads each result. Compare the dog, bow tie and scenery in the screenshots. A caption alone is insufficient.
3. Immediately after each job compare the exact ComfyUI input and output with `original.sha256` and `sha256` from its corresponding checkpoint. Run `sudo python3 -IB tests/integration/images.py edit --mode dev --source-sha "$original" --output-sha "$output" --prompt-id "$job"`. Use the verified provider prompt ID. For earlier CPU checkpoints without a job ID the helper accepts a unique matching output hash. Append `--darken` for a black coat edit when the saved original prompt describes warm fur. Check the source of `collar` against the preceding result and the source of `darken` against `image-barnaby.json`.
4. Run `question`, `ambiguous` and `missing`. Expect no image calls for a question, conflicting references or an empty chat. Stop the idle test worker. Run `versions` to check both saved files and compare dark pixel coverage. Run `outage` to check a single failed call, an error and a labelled draft after reload. Restart the test worker and check health.

## Guest checks and failure drills

Run the following in a fresh, dedicated development lab. The release audit checks image and container identities, mounts, secret exposure, browser origins, schema and runner permissions. The provider check with `--public-search` sends one synthetic public query. Keep that probe and all health checks outside the measured browser search windows.

```bash
sudo python3 -IB tests/integration/release.py --mode dev
sudo python3 -IB tests/integration/providers.py --mode dev --public-search
sudo python3 -IB tests/integration/web-policy.py --mode dev
sudo python3 -IB tests/integration/lifecycle-full.py --mode dev --dedicated-lab terminal
sudo python3 -IB tests/integration/lifecycle-full.py --mode dev --dedicated-lab images
sudo python3 -IB tests/integration/lifecycle-full.py --mode dev --dedicated-lab repeat-install
```

- For the document test, disconnect only `localai-dev_webfetch` from `localai-dev-open-webui-1` with `sudo docker network disconnect localai-dev_webfetch localai-dev-open-webui-1`. Confirm no default route and run the release audit with `--offline`. Use `sudo docker network connect localai-dev_webfetch localai-dev-open-webui-1` afterward. Verify normal connectivity again. Use the corresponding deployment names on the clean VM.
- Record resources from a second terminal with `sudo python3 -IB tests/integration/resources.py --mode dev --seconds 7200 > "$HOME/resources.csv"`. The guest active estimate is total less available RAM. Container figures include file cache. Initial visible activity in `runs.jsonl` can include a citation or tool preview.
- Optionally compare CPU prompt processing with `sudo python3 -IB tests/integration/cpu.py --mode dev --dedicated-lab` on an idle guest with four vCPUs. It runs the same pinned model pair in temporary networkless containers and compares two samples per setting after warm-up. Browser jobs must be timed separately.
- Copy the CSV to the private evidence folder. To correlate browser results and guest samples, use `python3 -IB tests/integration/timings.py --resources /private/resources.csv --runs /private/runs.jsonl --port 18081`. Use CSV files from one VM and project. Check time alignment first. Gaps over 20 seconds are flagged. Sampled peaks are lower bounds. If tests overlap, the measurements include both workloads.
- After a generation run `sudo python3 -IB tests/integration/images.py generate --mode dev --output-sha "$output"` using the matching private checkpoint. After the colour edit use `sudo python3 -IB tests/integration/images.py edit --mode dev --source-sha "$original" --output-sha "$output" --colors ff0000 0000ff`. Use the two complete hashes from `image-edit.json`. Job history is process-local and disappears at restart.
- For each `off`, `live` or `outage` web run, use its UTC start and end timestamps from `runs.jsonl` in `sudo python3 -IB tests/integration/web-count.py --mode dev --since "$start" --until "$end" live`, changing the last argument to match. Confirm clock alignment. The guard test separately reads the official documentation and tries a local address. `web-policy.py` exercises a real 302 fixture with the packaged loader in a disposable networkless container.
- For an idle service, run `sudo python3 -IB tests/integration/recovery.py --mode dev --dedicated-lab stop comfyui`. Replace `comfyui` with `searxng` or `llama-cpp` for those outages. For the text outage launch `text-outage.cjs` first and create `test-text-stopped` in the private evidence directory only after Linux confirms the failure. Use `record` instead of `stop` for a healthy Open WebUI restart.
- Run the `terminal` exercise on an idle lab between browser tests. It stops Fastify and Traefik in turn, verifies degraded diagnostics and restarts each from Bash. It never stops both at once. The dashboard has no access to these terminal-only targets.
- For ComfyUI use `continuity.cjs` to confirm the restart while a local text turn is running. Otherwise run `restart.cjs` with `LOCALAI_RESTART` set to the service name. Concurrent submission must return 409, then a retry must replay the result without restarting again. Run the same guest command with `verify` instead of `stop`. If browser recovery fails, use the terminal steps in the operator guide. The exercise refuses deployment instances outside the clean test port.
- In the dedicated development VM, start `runner-outage.cjs` when no operations are pending. At its first prompt run `sudo systemctl stop localai-dev-runner.service`. When it confirms seven stale rows and unavailable actions, run `sudo systemctl start localai-dev-runner.service`. Always start the unit again even if an assertion fails. Require automatic recovery of the controls and no new audit entry.
- Perform a model switch and cold boot, take a protected backup, and test the separate restore as described in the operator guide. To release resources between installations run `sudo python3 -IB tests/integration/pause-lab.py --mode dev --dedicated-lab`. It refuses pending model jobs and retains the containers and volume. Resume with `sudo ./scripts/install.sh --mode dev --yes`. It can also park a test restore.
- For the equivalent deployment rehearsal, use `--mode deploy` on the registered disposable lab. The parking helper rejects other deployments. After checking the isolated restore, park it with `--mode restore`, then resume the original deployment with `sudo ./scripts/install.sh --mode deploy --yes`.
- Only on the disposable restore, run `sudo python3 -IB tests/integration/rollback.py --disposable-restore`. This deliberately interrupts dependencies and temporarily changes the copied database. Check a fresh login and saved contents again before considering recovery complete. Keep the original backup outside the VM.

## Persistence checks

First populate the dedicated lab using the browser cases. Wait for all jobs to finish. Do not edit data, sign in or change the source archive while comparing checkpoints. The script stores private fingerprints under the test installation, outside the backed-up data. It checks the actual model, projector and embedding mounts, saved chat content, knowledge links, account, memories, uploads, credentials, container identities, boot ID and release.

```bash
verify_state() {
  sudo python3 -IB tests/integration/persistence.py --mode dev --dedicated-lab "$1"
}
verify_state record
sudo ./scripts/maintenance/model.sh --mode dev text
verify_state switch
sudo ./scripts/maintenance/model.sh --mode dev alternative
verify_state switch
sudo ./scripts/deploy-images.sh --mode dev llama-cpp comfyui open-webui
verify_state replace
```

After shutting down and cold starting the guest, wait for full readiness and run `sudo python3 -IB tests/integration/persistence.py --mode dev --dedicated-lab reboot`. Use fresh browser sessions to exercise the old chats. Run `record` again immediately before taking the backup. Park the development stack. After a successful isolated restore and before making any new chats, run the same check with `restored`. It requires seven different container identities and a new volume, plus matching contents in the stopped source and running copy. Test retained content separately in the browser. Verify each target independently with the lab record for its mode.
