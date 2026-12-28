# LocalAI requirements

## Current direction · 28 December 2026

The owner selected local CPU inference, desktop GPU inference and a future AWS option. Follow the [migration plan](docs/migration-plan.md) and [M01–M36 checklist](tasks.md#localai-migration-tasks) for new work. They replace the previous VirtualBox rollout sequence. The existing installation keeps its original local-only rules until cutover.

Clean up the codebase, move to Ubuntu Server 24.04 on Hyper-V and establish private Tailscale access before starting AWS work. Use one reusable Docker GPU implementation with independent chat/vision and image/editing roles. Prove both on the Windows RTX 3070 Ti. Retain manual offline CPU choices, verified model caches, local data ownership and host-controlled worker lifecycle.

For the migrated installation, use separate private HTTPS origins and permissions for chat and Operations. Keep local recovery, both application logins, the restart allowlist and the restricted selector. Preserve the user journeys below with the new origins. Test denial of unapproved clients and direct provider access. Move to the dedicated Ubuntu laptop after development.

## Earlier two-worker trial

The [revised design](https://chatgpt.com/space/page_0ac2121a68388191a24d4676576c4cfa) and [30 implementation tasks](https://chatgpt.com/space/page_e6291fed0f98819193b3fa6adab627d8) extend Phase 1. Package GPU inference and S3-compatible model storage under [docker/](docker/README.md). Preserve offline CPU support. Allow independent, authenticated processor selection through Operations and Ubuntu. Keep worker lifecycle on the host, all durable user data in Ubuntu and the existing recovery allowlist intact. Default to both GPU routes after commissioning. Keep AWS infrastructure outside this trial.

## Original CPU release

The owner uses two sites on one Windows PC. Ubuntu Server 24.04 in VirtualBox runs Docker Engine, Compose and a systemd recovery service. Source stays in the LocalAI folder. Runtime data, VM disks, credentials and protected backups stay outside the checkout and OneDrive. No remote access, host GPU dependence or cloud inference belongs to this release.

## User journeys

1. Sign in to Open WebUI at `http://ai.localhost`. Registration stays closed. Stream replies, reopen conversations, upload a diagram and ask what it shows. Replacing llama.cpp must preserve history, attachments, the stable model alias and account.
2. Use an account preference across chats. Keep project instructions, decisions and knowledge separate. Older transcripts require an explicit reference, even in the same project. Manual sync is an owner action on a dedicated collection. Never watch or modify a Windows directory.
3. Retrieve facts from local text, source and text PDFs. Keep extraction and embeddings local. Empty projects must never search other collections. Check the actual passages as well as the response.
4. With image features enabled, generate a real inline image with a caption in one message. Edit a supplied image without altering the original. Keep both available when ComfyUI is offline.
5. Keep web search off in new chats. Only the chat where the owner enables it may search and read public web pages. External search engines receive the query. Block local network targets, including redirects.
6. Sign in separately at `http://platform.localhost`. Monitor seven services, run checks and confirm a restart of one of Open WebUI, llama.cpp, ComfyUI or SearXNG. No remote command execution, provisioning, deployments or access to chat content in this application.
7. Prepare, deploy and restart images separately. Validate development and deployment modes, a cold boot, an isolated backup restore and a second clean installation on Linux.

## Architecture and acceptance

Traefik has one browser entry point and a separate, unpublished entry point for provider requests. Open WebUI owns the local database, index, uploads, memory and saved images. One CPU model service handles text and vision. A separate CPU service handles image jobs. Fastify accesses the Linux runner over a restricted Unix socket. Only the guest operator and runner use Docker. No application or proxy receives the Docker socket.

The [approved design](https://chatgpt.com/space/page_96f7e619fda48191b2806cff50824c7e) and [implementation checklist](https://chatgpt.com/space/page_938c1729d5fc8191aba1d12ae52239b2) define T01–T40 and A01–A08. Acceptance requires browser evidence from Windows with real local models. Passing a route check alone cannot establish a user journey. See [the implementation record](CODEX.md) for the current evidence.
