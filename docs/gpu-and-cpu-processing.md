# LocalAI Phase 2 — CPU and GPU processing

This is the agreed implementation specification. The [operator guide](operations.md) covers installation and explicit switching. The [architecture](architecture.md) describes the trust boundaries. The [test guide](../tests/README.md) and [evidence ledger](../CODEX.md) distinguish implemented changes from completed acceptance.

**Release status** — Development candidate. Physical GPU acceptance and performance comparison remain open. Use the existing CPU release for the owner deployment until the relevant gates pass.

## 1. Objective

Extend LocalAI to support CPU and NVIDIA GPU processing independently for its two inference services. Preserve all existing functionality, persistent data and privacy controls.

Develop the system for **native Ubuntu deployment**, with VirtualBox remaining the development environment. Prepare both inference services to run independently on future AWS GPU infrastructure.

The first release will retain the existing models so that performance improvements can be measured accurately.

## 2. Architecture

### Target deployment

```mermaid
flowchart TB
    User[Owner] --> Traefik
    subgraph Local["Native Ubuntu — LocalAI"]
        Traefik --> WebUI[Open WebUI]
        Traefik --> Operations[Operations Dashboard]
        WebUI --> Storage[(Conversations, files and memory)]
        WebUI --> Search[SearXNG]
        WebUI --> Embeddings[CPU embeddings]
        WebUI --> Router[Private Traefik routes]
        Router --> Text[Chat and vision worker]
        Router --> Image[Image worker]
        Text --> CPU1[CPU]
        Text --> GPU1[NVIDIA GPU 1]
        Image --> CPU2[CPU]
        Image --> GPU2[NVIDIA GPU 2]
    end
    subgraph AWS["Future AWS infrastructure"]
        AWS1[GPU worker — larger chat and vision model]
        AWS2[GPU worker — image model]
    end
    Router -. Future private connection .-> AWS1
    Router -. Future private connection .-> AWS2
```

Each worker uses one selected processing mode. The diagram shows the available alternatives.

### Supported configurations

| Configuration | Chat and vision | Image generation and editing | GPUs used |
|---|---|---|---:|
| CPU only | CPU | CPU | 0 |
| Accelerated chat | GPU 1 | CPU | 1 |
| Accelerated images | CPU | GPU 1 | 1 |
| Full acceleration | GPU 1 | GPU 2 | 2 |

### Agreed processing rules

- LocalAI may use a maximum of two physical GPUs at any time.
- Chat and vision share one GPU.
- Image generation and editing share a separate GPU.
- A single GPU may be reassigned manually after its previous service releases it.
- Simultaneous GPU sharing between the two services is prohibited.
- GPU failure requires manual recovery or processor switching.
- CPU installations remain completely independent of NVIDIA software.
- Document extraction, embeddings and retrieval remain on CPU.

### Existing models

| Component | Model | Processing |
|---|---|---|
| Chat | Qwen3.5 2B Q4_K_M | CPU or GPU |
| Vision | Matching F16 projector | Same device as chat |
| Alternative chat | Qwen3.5 0.8B | CPU or GPU |
| Images | SD-Turbo | CPU or GPU |
| Embeddings | all-MiniLM-L6-v2 | CPU |

The existing `local-assistant` alias, context window, image workflows and saved conversations remain compatible.

### Technical foundation

The current llama.cpp configuration explicitly disables GPU layers. ComfyUI uses CPU-specific PyTorch packages and the `--cpu` startup flag. Both require dedicated CUDA variants.

Use [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/supported-platforms.html), [Docker Compose GPU reservations](https://docs.docker.com/compose/how-tos/gpu-support/), [llama.cpp CUDA builds](https://github.com/ggml-org/llama.cpp/blob/master/docs/docker.md) and [CUDA-enabled PyTorch](https://pytorch.org/get-started/previous-versions/).

## 3. Implementation task list

Tasks within each phase follow the listed order. Each phase must satisfy its acceptance gate before integration proceeds.

### Phase 2A — Configuration and compatibility

| ID | Task | Completion criteria |
|---|---|---|
| G01 | Establish the CPU baseline | Record current functional results, model revisions, timings and resource consumption. |
| G02 | Define processing configuration | Store independent processor, device, model and execution-location settings for each inference service. |
| G03 | Preserve existing installations | Existing manifests resolve to CPU processing without requiring GPU dependencies or changing stored data. |
| G04 | Implement hardware detection | Identify NVIDIA devices, physical UUIDs, driver versions and available VRAM. |
| G05 | Implement GPU allocation | Enforce exclusive role assignments and the two-GPU limit across managed installations. |
| G06 | Validate configuration | Reject unavailable devices, duplicate assignments and incompatible processing configurations before deployment. |

**Acceptance gate**

Existing CPU installations continue operating unchanged. Invalid GPU configurations cannot interrupt a healthy installation.

### Phase 2B — GPU inference

| ID | Task | Completion criteria |
|---|---|---|
| G07 | Prepare CUDA llama.cpp | Pin a compatible GPU image or reproducible CUDA build. |
| G08 | Enable accelerated chat | Verify model layer execution on the selected GPU. |
| G09 | Enable accelerated vision | Verify the matching projector executes on the same GPU. |
| G10 | Prepare CUDA ComfyUI | Create a separate, hash-locked CUDA dependency set while retaining the CPU build. |
| G11 | Enable accelerated generation | Generate real images using the existing SD-Turbo workflow. |
| G12 | Enable accelerated editing | Verify uploaded images, saved-image edits, colour adjustments and captions. |
| G13 | Validate device isolation | Each GPU container can access only its assigned physical GPU. |

**Acceptance gate**

Both services support genuine GPU execution while retaining their existing CPU implementations.

### Phase 2C — Deployment and processor switching

| ID | Task | Completion criteria |
|---|---|---|
| G14 | Extend Compose configuration | Resolve all four processing combinations in development and deployment modes. |
| G15 | Extend image lifecycle management | Track CPU and CUDA image variants independently, including prepared, current and previous versions. |
| G16 | Implement processor switching | Allow an authorized Linux operator to change one service without rebuilding unrelated services. |
| G17 | Protect active requests | Prevent switching during active inference, image jobs and incomplete transfers. |
| G18 | Implement manual recovery | Retain the selected configuration during outages and allow an explicit CPU switch. |
| G19 | Implement safe GPU reassignment | Confirm the old worker has released the card before another service can claim it. |
| G20 | Verify reboot persistence | Restore valid selections after startup and report missing or changed hardware. |

GPU assignments must use physical device UUIDs. Maintain a persistent allocation record and a host-wide lock covering development, deployment and restore installations.

A failed configuration change should restore the previous working configuration. An unexpected runtime failure must leave the affected service unavailable until the operator intervenes.

**Acceptance gate**

All supported processor transitions preserve conversations, files, model identities and unrelated services.

### Phase 2D — Operations and monitoring

Extend the existing dashboard to display processing information.

| Service | Processor | Device | Model | Status |
|---|---|---|---|---|
| Chat and vision | GPU | GPU 1 | Qwen3.5 2B | Ready |
| Image generation | GPU | GPU 2 | SD-Turbo | Ready |
| Document embeddings | CPU | — | MiniLM | Ready |

| ID | Task | Completion criteria |
|---|---|---|
| G21 | Extend health reporting | Report configured processor, effective processor, assigned device and availability. |
| G22 | Add GPU monitoring | Display GPU name, VRAM usage, utilization and temperature when supported. |
| G23 | Detect processing failures | Identify missing drivers, unavailable devices, insufficient memory and unexpected CPU execution. |
| G24 | Update dashboard | Show processing information and actionable recovery guidance without exposing private content. |
| G25 | Preserve recovery permissions | Retain independent authentication and the existing four-service restart allowlist. |

Processor switching will use the trusted Linux administration interface. The dashboard remains responsible for monitoring and approved recovery actions.

**Acceptance gate**

A GPU outage is clearly visible, and unaffected services remain operational.

### Phase 2E — Portable inference workers

| ID | Task | Completion criteria |
|---|---|---|
| G26 | Separate worker deployment | Package chat/vision and image workers as independently deployable Compose services. |
| G27 | Define worker compatibility | Verify model identity, supported capabilities, execution device and workflow versions. |
| G28 | Implement private worker routing | Preserve existing internal provider hostnames and support authenticated private worker connections using mutual TLS. |
| G29 | Test independent chat workers | Verify streaming, vision, native tools and failure handling across the worker boundary. |
| G30 | Test independent image workers | Verify uploads, queue tracking, WebSockets, result downloads and conversational editing. |
| G31 | Implement worker data controls | Restrict temporary files, prevent sensitive request logging and isolate worker storage. |
| G32 | Simulate remote failures | Test disconnection, timeout, worker replacement and uncertain job completion. |

Use isolated local test workers and synthetic data during development. Keep each image job on the same worker throughout its lifecycle. Never automatically replay an uncertain submission.

A disconnected GPU worker retains its allocation until it is confirmed stopped or prevented from processing further work.

**Acceptance gate**

Both inference services can operate independently of the main application through a private connection, without AWS infrastructure.

### Phase 2F — Acceptance and release

| ID | Task | Completion criteria |
|---|---|---|
| G33 | Run repository validation | Pass ShellCheck, Python, TypeScript, automated tests and every applicable Compose configuration. |
| G34 | Repeat CPU acceptance | Verify every existing Phase 1 owner journey. |
| G35 | Test single-GPU configurations | Verify both hybrid modes and manual GPU reassignment. |
| G36 | Test dual-GPU configuration | Verify simultaneous inference on distinct physical GPUs. |
| G37 | Test failures and recovery | Exercise GPU loss, memory exhaustion, interrupted jobs, reboot and manual CPU recovery. |
| G38 | Test backup and restore | Create an encrypted backup and restore it in isolation on CPU-only hardware using the matching release. |
| G39 | Benchmark performance | Compare CPU and GPU processing using identical models, inputs and settings. |
| G40 | Complete release documentation | Update the operator guide, architecture, source inventory, test procedures and evidence ledger. |

## 4. Acceptance requirements

### Functional acceptance

All configurations must preserve:

- Streaming conversations and saved history.
- Personal memory, project isolation and explicit transcript references.
- Document uploads, knowledge retrieval and citations.
- Vision, image generation and conversational editing.
- Original images, saved versions and failure drafts.
- Native tools and explicit web-search consent.
- Independent operations authentication and service recovery.

### Hardware acceptance

| Environment | Required verification |
|---|---|
| VirtualBox development VM | CPU functionality, configuration validation, simulated hardware failures and private worker communication |
| Native Ubuntu without GPU | Complete CPU installation without NVIDIA dependencies |
| Native Ubuntu with one GPU | Both hybrid configurations and exclusive manual reassignment |
| Native Ubuntu with two GPUs | Concurrent chat/vision and image processing on separate devices |

The installed VirtualBox version cannot provide the required CUDA passthrough. [Oracle documents this limitation](https://docs.oracle.com/en/virtualization/virtualbox/7.0/user/vboxmanage.html). Physical GPU acceptance therefore requires suitable native Linux hardware.

### Performance acceptance

Measure the following on identical hardware and model configurations:

- Time to first response token and tokens per second.
- Complete chat and vision response times.
- Image generation and editing times.
- CPU, RAM and VRAM consumption.
- Concurrent chat and image processing.
- Model startup and recovery times.

Require measured acceleration for each GPU workload, successful device verification and preserved functional quality. Record cold-start and warmed-up results separately.

## 5. Future AWS integration

The architecture must accommodate the following eventual deployment.

| Component | Intended location |
|---|---|
| Open WebUI and authentication | Local Linux |
| Conversations, memory and knowledge | Local Linux |
| Document processing and embeddings | Local Linux |
| Saved images and uploads | Local Linux |
| Traefik and Operations | Local Linux |
| SearXNG | Local Linux |
| Larger chat and vision model | AWS GPU 1 |
| Image generation and editing model | AWS GPU 2 |

Each future AWS worker will have one assigned GPU. The two-GPU limit applies across all managed local and remote workers combined.

Future AWS integration must provide private connectivity, authenticated worker endpoints, explicit authorization for remote processing, temporary-data controls, instance lifecycle management and spending limits.

Remote inference will necessarily transmit relevant prompts, conversation context, retrieved passages and image inputs to the selected worker. Persistent application data remains local.

Cloud provisioning, instance selection, larger model selection, private network deployment, automatic instance startup and shutdown, and live AWS testing remain deferred until the AWS phase.
