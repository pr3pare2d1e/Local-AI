# LocalAI GPU and model storage setup

Run the GPU host from this directory with Docker Desktop using WSL 2. Keep the existing Ubuntu Compose project and its CPU model files. The new project does not require a native Windows launcher, connector, Python installation, scheduled task or background service.

| Component | Build and setup |
| --- | --- |
| Full Windows simulation | [compose.gpu.yml](compose.gpu.yml) |
| Chat and vision, images and edits, two authenticated gateways | [GPU Dockerfile](gpu/Dockerfile) · [Worker guide](gpu/README.md) |
| Private S3 API, object store, credential setup, seeder and verified loaders | [Storage Dockerfile](storage/Dockerfile) · [Storage Compose](storage/compose.storage.yml) · [Storage guide](storage/README.md) |
| Configuration templates | [Windows](gpu/example.conf) · [Ubuntu](gpu/ubuntu.example.json) |

The Dockerfiles and build inputs ship with the project. Keep images, volumes, weights, keys and logs outside this OneDrive checkout. Keep the adjacent `models/` manifests available.

## 1. Check the lab first

Use the [migration tasks](../tasks.md#localai-migration-tasks) in order. Start with a separate, identified Ubuntu lab on loopback and demonstrate CPU recovery. Do not start workers until the private path is approved and both the host bind and firewall have been checked. The Windows gateway bind in this revision is still the old trial setting. The paired loopback and forwarding change is due at M16. Do not use a LAN address as a workaround.

The old adapter pair belongs to its archived release. The current importer accepts only a native installation and the version 2 [Ubuntu profile](gpu/ubuntu.example.json). Old profiles remain readable for recovery.

## 2. Prepare the three private endpoints

Keep private copies of the templates outside OneDrive. Use `nvidia-smi --query-gpu=uuid --format=csv,noheader` on each GPU host. Replace every example identity. Prepare one or both roles. The sample shows both roles on one authorized card.

| Field | Required value |
| --- | --- |
| `guest` and `guest_id` | Ubuntu device IPv4 address and stable `Self.ID` from [Tailscale status](https://tailscale.com/docs/reference/tailscale-cli#status). |
| `roles` | One entry per prepared `llama-cpp` or `comfyui` role. Omit unprepared roles. |
| `host` and `peer_id` | The role's Tailscale device address and corresponding peer `ID`. Verify both devices independently. Use [device addresses](https://tailscale.com/docs/reference/reserved-ip-addresses) directly. |
| `tls_name` and `port` | Distinct private server certificate names matching `TEXT_HOST` or `IMAGES_HOST`. Text uses 8443 and images use 8444. |
| `device` | Full GPU UUID. A shared UUID must belong to the same node and installation. An idle or parked profile retains ownership. |
| `model_revision` | Exact approved model revision for the role. Match the current text model and projector or SD-Turbo. The exported contract also pins the files, role, installation, software and workflow hashes. |
| `MODEL_STORAGE_URL` | The model loaders alone use `https://models:8333` inside Docker. |

The guest checks both node identities, the destination and the Linux route via `tailscale0`. The TLS name is verified independently from the IP. The operator browser cannot supply any of these values. A different role on another host needs its own trust files, IP, peer ID and card identity. A change of active destination or credentials requires selecting CPU first. Removing or moving a reserved device requires a separate retirement procedure. Do not delete the profile to free a reservation.

From **this docker directory** in PowerShell, run the steps separately. Stop at the first error. The sample configuration path below is outside the project.

```powershell
$worker = @('--env-file', "$HOME/LocalAI-Lab/gpu.conf", '-f', 'compose.gpu.yml')
docker compose @worker --profile setup --profile seed config --quiet
docker compose @worker --profile setup run --build --rm init-secrets
```

## 3. Register the Ubuntu client and export both definitions

Use pinned SSH for the dedicated lab. Transfer only the required client directories from `GPU_SECRETS/ubuntu/` and the edited `profile.json` to a private staging folder on Ubuntu. The following example assumes both roles and `$HOME/worker-client`. Omit the directory and export command for a role absent from the profile. Keep server keys and storage credentials on the GPU host. Each role has an independent CA and client. The two client folders are not interchangeable. Use fresh identities and distinct staging paths per installation.

```bash
sudo install -d -m 700 /root/localai-client
sudo install -m 600 "$HOME/worker-client/profile.json" /root/localai-client/
for role in text images; do
  sudo install -d -m 700 "/root/localai-client/$role"
  sudo install -m 600 "$HOME/worker-client/$role"/{ca.pem,client.pem,client.key} "/root/localai-client/$role/"
done
sudo ./scripts/maintenance/processor.sh configure --profile /root/localai-client/profile.json
umask 077
sudo ./scripts/maintenance/processor.sh export llama-cpp > "$HOME/worker-client/text.json"
sudo ./scripts/maintenance/processor.sh export comfyui > "$HOME/worker-client/images.json"
```

Registration does not change the active routes. Return the exported definitions over the same verified connection. Save `text.json` as `GPU_SECRETS/text/worker.json` and `images.json` as `GPU_SECRETS/images/worker.json`. Limit access to the intended operator and Docker processes. Re-export after changing the approved model pair, workflows or worker code. Each gateway checks its own configuration and cache. A different installation needs a fresh set of identities.

## 4. Seed and start the services

Follow the [model directory layout](storage/README.md#prepare) using verified copies of the approved weights. Leave the originals on Linux. Keep `MODEL_TEXT_VARIANT=alternative` for the default 2B release and matching projector. Avoid other transfers during inference. Complete storage setup before starting the workers.

```powershell
docker compose @worker up -d --build --wait models seaweed
docker compose @worker --profile seed run --build --rm seed-models
docker compose @worker run --build --rm load-images audit image
docker compose @worker run --build --rm load-text audit text
docker compose @worker up -d --build images-gateway
docker compose @worker ps -a
```

Commission images first. Complete the image tests and then start text with `docker compose @worker up -d --build text-gateway`. The two loaders exit successfully after verification. With both listeners up, run `..\tests\integration\lab-readiness.ps1 -Phase private-network -Profile "$HOME/LocalAI-Lab/profile.json"` against your private profile copy. Verify the guest-only firewall scope separately. Keep the verified caches between restarts. Ordinary starts use `docker compose @worker up -d images-gateway text-gateway`. Never use volume deletion as a restart procedure.

## 5. Select processors and verify

Use [Operations or the Ubuntu terminal](../docs/operations.md#private-docker-workers). Switch each prepared role to GPU during commissioning. The two manual choices persist across reboots and outages. Keep both selected on GPU after successful commissioning unless the owner changes them. An unavailable GPU never silently switches to CPU.

Use the [lab tests](../tests/README.md#two-worker-acceptance) after setup and changes. A green service status alone does not prove GPU inference. Keep the owner release unchanged until all required checks, including lower warm medians for each image workflow, pass. Windows starts and stops these workers locally. No AWS resources are created.
