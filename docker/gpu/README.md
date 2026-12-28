# Portable GPU workers

Use [the worker Compose project](../compose.gpu.yml) on the GPU host. Its build definitions are [the GPU Dockerfile](Dockerfile) and [the storage Dockerfile](../storage/Dockerfile). Docker stores the built image layers and named volumes outside the checkout. No PowerShell service, reverse connection or Python installation on Windows is needed.

The image worker keeps model inference on CUDA with `--highvram`. ComfyUI 0.50 needs host memory for the NumPy mask step used by recolor and darken. Each completed job still requires measured GPU convolutions. After changing the worker, regenerate its assignment and test both mask operations alongside generation and regular editing.

## Before the first start

Work in a separate test installation. These commands assume PowerShell at the repository root, Docker Desktop using Linux containers on WSL 2, and one visible NVIDIA card. Check Windows memory and commit headroom, Docker disk capacity and the guest heartbeat before builds or transfers. Stop if resources are low. Never run a large model transfer during a benchmark.

1. Configure a dedicated VirtualBox host-only network. Keep NAT as the sole default route. Assign the Windows host and Ubuntu guest separate fixed addresses. Allow inbound TCP to the two gateway ports only from that guest on the dedicated adapter. Check for broader existing firewall rules. Verify isolation before sending any data.
2. Copy [example.conf](example.conf) outside the checkout and OneDrive. Edit the absolute paths, the Windows host-only IPv4 address, port numbers and certificate names. Never use a wildcard, LAN address or loopback in `GPU_BIND_IP`. The names and ports must match the private URLs in Ubuntu. For this example they are `https://text.lab.test:8443` and `https://images.lab.test:8444`. The model endpoint `https://models:8333` resolves on the internal storage network only.
3. Create two private host directories at `GPU_SECRETS` and `MODEL_SEED_DIR` with owner-only access. Start with an empty secrets directory. Under the seed directory place model files in `text/<revision>/` and `image/<revision>/`. Use the exact [2B model and projector](../../models/alternative.json) for `MODEL_TEXT_VARIANT=alternative`. For the smaller trial, set `MODEL_TEXT_VARIANT=text` and use the [0.8B model and projector](../../models/manifest.json). Both use the image checkpoint from the latter manifest. Match the models selected in Ubuntu.

Validate the resolved Compose configuration. Inspect both published addresses and ports before launching. The following PowerShell array is just a shortcut for Compose arguments in this terminal.

```powershell
$worker = @('--env-file', "$HOME/LocalAI-Lab/gpu.conf", '-f', 'docker/compose.gpu.yml')
docker compose @worker --profile setup --profile seed config
docker compose @worker --profile setup run --rm --build init-secrets
```

Transfer only the contents of `GPU_SECRETS/ubuntu/` securely to the Ubuntu operator. Keep the generated server private keys and storage credentials on the GPU host. Adapt the [Ubuntu profile](ubuntu.example.json) and use the [operator guide](../../docs/operations.md) to register the endpoints and export the two approved worker definitions. Place each exported `worker.json` in the corresponding `GPU_SECRETS/text/` or `GPU_SECRETS/images/` folder. Make the files readable to uid 10001 inside the relevant containers. Do not share an installation identity between the lab and the owner.

## Load and start

Run each step separately and stop on an error. Wait for the object store to initialize before seeding. Check [storage permissions and recovery](../storage/README.md) before loading either engine. An ordinary restart with a verified cache skips all S3 requests. The one-time seeder alone receives write credentials. The engines and gateways get read-only model mounts.

```powershell
docker compose @worker up -d --build --wait models seaweed
docker compose @worker --profile seed run --rm --build seed-models
docker compose @worker run --rm --build load-images audit image
docker compose @worker run --rm --build load-text audit text
docker compose @worker up -d --build images-gateway
docker compose @worker ps -a
docker compose @worker up -d --build text-gateway
docker compose @worker ps -a
```

Use the Ubuntu tests after initial setup or a model or software change. Commission images first. Check both workers with real overlapping requests before rollout. Ordinary health checks read readiness, device, model and job status without generating content. A Docker health check alone cannot prove inference. Switching a workload to the Ubuntu CPU leaves the corresponding Windows containers running.

## Stop, restart and update

Wait for active work, saved image acknowledgements and pending jobs to clear. Switch the affected workloads to CPU first if the assistant needs to remain available. Stop only the named services. The final line starts both workers with their loaders and existing caches. Test it with the store offline after both models have been verified.

```powershell
docker compose @worker stop images-gateway text-gateway
docker compose @worker stop comfyui llama-cpp
docker compose @worker stop seaweed models
docker compose @worker up -d images-gateway text-gateway
```

To change a model, stop its gateway and engine first. Update the trusted Ubuntu selection, matching manifest and exported definition. Reseed if needed, then recreate the affected services and rerun their acceptance tests. Keep the previous verified set until the replacement passes. Never delete a named volume to troubleshoot connectivity.

## What counts as GPU evidence

Only the engines receive GPU access. Each requires one physical device. In this simulation both containers see the same card. The two private engine networks, two gateways and storage network are separate. Each gateway checks the client certificate, selected contract, model hashes and device identity. Ubuntu checks the worker identity and server certificate. The gateways reject mismatched runs and admit no Docker, shell or restart operations.

The text engine uses [NVIDIA CUPTI callbacks](https://docs.nvidia.com/cupti/12.8/main/main.html) in the llama.cpp process. The gateway samples successful CUDA kernel and graph launches across one request in its single inference slot. A missing counter blocks readiness and a request without new launches fails. The image engine samples CUDA convolution events inside ComfyUI. Its gateway matches an allowed workflow, request, prompt ID and output digest to the saved result. The temporary inputs, outputs and counters live in bounded memory-backed volumes. Restarting a gateway or engine invalidates prior proof. Unconfirmed work must be reconciled on Ubuntu before retrying.

## Repeatable checks

The authenticated health response reports `activeProof` while a job has observable GPU progress and `lastProof` once the gateway has observed the completed inference. Match the run, request ID and kind. Compare increasing `operations` values within each role during a common time interval measured by the test client. A timestamp alone cannot demonstrate progress. Image counts are sampled every 32 convolutions. Text counts include CUDA graph launches and kernel launches, so the units differ. Verify successful output and storage separately before counting a job as passed.

Run `python3 -IB docker/gpu/test_compose.py` in the Ubuntu checkout to resolve the example without pulling models. Run `python3 -IB docker/gpu/test_gateway.py` inside a network-isolated test container with the source mounted read-only, OpenSSL, Python 3.12 and the locked gateway dependencies. These tests use synthetic CUDA observations and temporary certificates. They do not establish physical GPU compatibility, isolation on the host network or faster end-to-end results.
