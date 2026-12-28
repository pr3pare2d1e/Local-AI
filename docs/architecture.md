# How the local assistant works

The Windows checkout is the source of truth. An Ubuntu working copy is built on ext4. The privileged guest runner uses a separate, root-owned release. Open WebUI owns the account, chats, uploaded content, memories, retrieval index and saved image files. Both inference containers are replaceable.

```mermaid
flowchart TB
  subgraph PC["Windows · loopback only"]
    A["ai.localhost"]
    B["platform.localhost"]
    Source["LocalAI source"]
    Archive["Encrypted backup"]
  end
  subgraph Guest["VirtualBox · Ubuntu Server · Docker Engine"]
    GW["Traefik · browser entry point"]
    Chat["Open WebUI"]
    Dash["React · Vite or nginx"]
    API["Fastify · operator API"]
    Gate["Traefik · private entry point"]
    Text["llama.cpp · text and vision"]
    Image["ComfyUI · generation and editing"]
    Search["SearXNG"]
    Data[("WebUI data volume")]
    Weights[("Verified read-only weights")]
    Ops["Guest systemd runner"]
    Scripts["Trusted Bash commands"]
    Linux["Linux working copy"]
  end
  A --> GW
  B --> GW
  GW -->|ai · all paths| Chat
  GW -->|platform · UI| Dash
  GW -->|platform · /api| API
  Chat --> Data
  Chat --> Gate
  Gate --> Text
  Gate --> Image
  Gate --> Search
  Weights --> Text
  Weights --> Image
  Weights -->|embeddings| Chat
  API -->|Unix socket| Ops
  Ops --> Scripts
  Source -->|verified transfer| Linux
  Linux -->|reviewed deployment| Scripts
  Data -->|offline copy and encryption| Archive
  Search -->|enabled query| Engines["Public search engines"]
  Chat -->|enabled web tool| Public["Public web page"]
```

The two Traefik boxes represent different listeners on the same container. Only the browser entry point is forwarded. The deployment maps Windows loopback TCP 80 to the NAT guest at `10.0.2.15:18080` and then to container port 8080. The three provider aliases resolve to Traefik on the internal chat network. A browser on Windows cannot address port 8081 through the project mappings.

| Caller | Route | Destination |
| --- | --- | --- |
| Owner in Chrome | `http://ai.localhost`, including `/api` and `/ws/socket.io` | Open WebUI |
| Owner in Chrome | `http://platform.localhost` | Vite in development or nginx in deployment |
| Operations UI | `http://platform.localhost/api/...` | Fastify with `/api` removed |
| Open WebUI | `http://text.ai.test:8081/v1` | llama.cpp with alias `local-assistant` |
| Open WebUI | `http://images.ai.test:8081` including `/ws` | ComfyUI |
| Open WebUI | `http://search.ai.test:8081/search` | SearXNG |

## Context and tools

Open WebUI retains native sign-in, model selection, chat history, workspaces, retrieval, uploads, memories, search and image handling. Two version-checked files in [docker/open-webui](../docker/open-webui) narrow the upstream tool set and preload the current folder’s readable attachments through its standard file processor. The build fails if the expected upstream integration points change. The shorter tool descriptions keep the prompt small on a CPU without AVX.

- Personal memory and the selected folder’s memory can appear together. Automatic post-chat memory review is off. Explicit memory entries are manageable in Open WebUI. A memory survives after its original chat is closed.
- For an explicit lookup of earlier messages in this conversation, the local adapter omits automatic memory recall and its paired hidden results from the model input. It preserves stored history, visible messages and other tool results. Ordinary requests and mixed questions about a saved preference continue to use the upstream memory system. This English-language cue helps the small model distinguish sources. It is separate from access control.
- A new chat receives no general chat-history tool. Explicit references supply selected transcripts as context. No model tool can enumerate all account files, notes or project collections in the standard configuration.
- Manual directory synchronization mirrors a selected root into a dedicated knowledge base. Open WebUI may remove a stale copy before uploading a replacement. Keep the originals and retry a failed sync from the same root. A sync has no filesystem writer on Windows.
- The model receives web tools only when that request has search enabled. Public queries and fetched pages leave the VM. This is an application setting. The WebUI and search service have outbound connectivity for these functions. Inference, embedded document processing and storage are local.
- The chat model reads images. The image tool sends a generation or edit workflow to ComfyUI. The original and saved replies belong to WebUI. ComfyUI work files are temporary and independent from the chat volume.

## Processor selection and worker isolation

The diagram above describes the original CPU deployment. The [Phase 2 candidate](gpu-and-cpu-processing.md) keeps the caller, model alias, persistent volume and provider hostnames. The operator chooses one processor and one location per role. The matching vision projector follows the chat model. Open WebUI has no GPU reservation, so embeddings and retrieval remain on CPU.

| Selection | Main Compose project | Separate worker project |
| --- | --- | --- |
| `local` | Traefik connects directly to the role on its own internal network. | None active for this role |
| `worker` | Traefik uses the same upstream name at the application boundary and one HTTPS destination behind it. | A mutually authenticated nginx ingress reaches one provider on a second internal network. |

Each private worker uses its own Compose project on the **same Linux Docker Engine**. The terminal generates its definition from the validated, merged service configuration, drops build dependencies and attaches the selected model read-only. The private bridge uses a small subnet chosen to avoid existing host routes. Only the worker gateway joins both its private bridge and the corresponding Traefik network. There are no published worker ports. Model inventory, stream and tool requests, WebSocket upgrades, uploads, queue reads, history and downloads follow fixed method and path rules. The two worker identities have different certificate authorities. The signing keys are discarded after issuance.

There is one destination per role. Traefik has no retry middleware. The gateway disables retry and buffering of inference requests. All stages of an image job use the same worker. A lost response leaves completion uncertain. The worker retains its current assignment until a verified stop. The writable image scratch directories and temporary directory on independent workers are each 128 MiB tmpfs mounts. They can use host swap. The worker and gateway have no Docker log stream. Saved images still come from Open WebUI. Local ComfyUI continues using the original per-mode working directory.

The root-owned installation manifest is authoritative. Missing processor settings mean local CPU. CPU and CUDA builds share model revisions and workflows, with separate image references and build receipts. The terminal verifies model checksums, resolved device reservations and worker capabilities. The worker label binds the model revision, configuration, provider release and image workflow hashes. Runtime checks also verify the mounted weights, llama.cpp model alias and vision endpoint, ComfyUI checkpoint inventory and reported PyTorch device. Docker reservations use the complete physical UUID. The provider sees its single assigned card as CUDA0. NVIDIA telemetry and container process ownership provide additional evidence for GPU execution.

Every switch holds the mode lock and the installation-wide processor lock. The registry in `/var/lib/localai/gpu-claims.json` admits one holder per role and one role per card, including a parked development or restore installation. The operator must release a GPU before assigning it elsewhere. A switch journals both settings, checks for active work, gates only the selected route, drains transfers, confirms shutdown by container ID and activates the new selection. A failed change attempts rollback. A runtime fault leaves the selection unchanged. A per-mode oneshot unit checks the saved identity before starting commissioned GPU containers at boot. The operations runner cannot select a processor or issue credentials.

AWS remains outside this release. A future worker on another engine would need private networking, explicit approval to send context or pictures, shared allocation and fencing across hosts, host-specific key provisioning, storage controls and spending limits. The current worker setting cannot contact a cloud endpoint.

## Two private Docker workers

The [Docker setup](../docker/README.md) adds a separate Compose project on the GPU host. Ubuntu uses the `remote` location for either or both roles. Five application containers remain in Ubuntu when both workers are external. Seven logical services remain visible. A dedicated VirtualBox host-only adapter carries the two authenticated inference routes. NAT remains the sole default. Each route pins the host-only IP, uses the configured DNS name for TLS verification and overwrites any client-supplied contract header. The contract includes the installation, role, device, model, inference software and workflows.

The Windows lab profile alone permits these two remote roles on one physical UUID. A configured profile reserves its card even while offline. The operator controls the worker containers. A CPU selection does not free the remote reservation. The two local model sets and their service images stay available without the remote store. Model loaders use separate S3 read credentials, versioned keys and separate verified volumes. The one-time importer has its own credentials. Application data never belongs in the model store.

The selector service listens on a separate protected guest socket. It accepts only a service, destination, current revision and request identifier. The dashboard and Linux terminal use the same locked change journal. Open WebUI holds a shared lock for a text turn, including streaming, tools and captions, and a second lock for image work. A switch must acquire the corresponding exclusive lock. An unconfirmed image stays pinned to the original worker run until reconciliation. Each new image request reads the current run before upload. Ordinary reboots and status checks never submit test prompts.

## Windows image processing

The following section describes the earlier connector for recovery of its own installations. The two-worker Compose project does not start it.

Only the VirtualBox image role accepts the `external` location. Open WebUI keeps using `images.ai.test:8081`. An image switch changes the private Traefik service, never the browser origins, chat route, model alias or storage. The deployment has seven logical services. On a standard CPU installation six application containers remain in Ubuntu when Windows takes the image role. The external receipt records the contract, version, device, installation and run. The CPU image and checkpoint stay prepared.

Windows connects to the loopback-only NAT port 22431. The unprivileged relay accepts private upstream connections on the installation's image bridge at 22432. Independent mutual TLS sessions protect the connector and the inner Traefik request. The connector forwards opaque bytes to one Windows loopback gateway on 22433. The gateway checks the paired role, allows specific image operations and validates the pinned workflow graph, filenames and request identity. ComfyUI stays on an internal Docker network. Only its process receives GPU access. The Windows launcher, connector and guest administrator have separate duties. See [connection and certificate management](windows-transport.md).

Open WebUI locks the admission directory during an image operation. For Windows it records the run, request identifier and state before sending image data, then the prompt identifier and final saved file identifier. The gateway checks the same identifiers for upload, submission, WebSocket events, history, downloads and acknowledgement. A save is confirmed using the actual Open WebUI file and returned image digest. Neither side automatically resubmits an uncertain job. The Linux gate blocks switches and backup until the outcome is known. Recovery can retrieve a verified image into protected VM storage without changing the conversation.

An idle, disconnected worker can be replaced by CPU manually. The old Windows GPU claim is retained separately from the selected processor. A clean shutdown requires an idle acknowledgement, local Windows process verification and a launcher-signed receipt for the exact installation, role, mode, device and run. The relay acknowledges durable delivery. Only the trusted Ubuntu command verifies the receipt and releases the claim. Reconnecting never reselects a processor. Neither dashboard nor runner can operate Windows Docker.

## Privilege and recovery

Only the root-owned runner and trusted terminal operator control guest Docker. Fastify has a read-only bind mount of the runner socket directory and a group-readable scrypt password hash. Browsers receive a separate host-scoped operator session. The runner accepts a fixed message shape, one allowlisted target, and a request UUID for a restart. It records outcomes in SQLite and checks for repeated request IDs. A disconnected runner makes the operations API unready. The API remains live during a provider outage.

Per-mode installation state lives in `/var/lib/localai/<mode>`. Development, deployment and restore have different Compose names, ports, owner volumes, configuration and audit databases. They can share verified weights under `/var/lib/localai/models`. Keep each mode in a different browser profile because cookies are shared between ports of the same hostname. Any local administrator with control of Windows or the Ubuntu guest can access the underlying storage. The installation is intended for a single trusted owner.

See the [operator guide](operations.md) for lifecycle commands, updates and recovery. The [task ledger](../tasks.md) records which behaviors have been tested.
