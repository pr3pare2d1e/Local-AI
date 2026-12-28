# LocalAI

A single-owner assistant and recovery dashboard running on Ubuntu. Open WebUI owns chat, knowledge, memory and images. The operations site handles monitoring and individual service recovery.

**Planned migration** — Start with the [project plan](docs/migration-plan.md) and [M01–M36 task list](tasks.md#localai-migration-tasks). Clean up shared code, move to Hyper-V, add private Tailscale access and verify both GPU roles on Windows. AWS follows a successful local migration. The instructions below describe the existing VirtualBox release and trial.

The [Phase 2 candidate](docs/gpu-and-cpu-processing.md) keeps both inference services on CPU by default. On a native Ubuntu host the Linux operator can assign one NVIDIA GPU to chat and vision, one to image generation and editing, or use a different processor for each. [Switching and recovery](docs/operations.md#choosing-processors) explains how to prepare and verify a selection. The installed VirtualBox deployment remains on its previous CPU release. Native Ubuntu CUDA acceptance is pending.

The [Docker GPU and model storage setup](docker/README.md) packages two independent inference services and a private S3-compatible store. The [Windows trial](CODEX.md#windows-gpu-and-storage-trial) demonstrated concurrent inference on one GPU using Docker Desktop and WSL 2. The [trial ledger](tasks.md#revised-docker-gpu-and-s3-candidate) records what was tested. Full routing, switching and persistence through Ubuntu still need verification. Keep the old image-only connector available for recovery.

## Use the installed VM

1. If **LocalAI-Phase1** is powered off, start it headlessly in VirtualBox. Allow several minutes after a cold start.
2. Open [chat](http://ai.localhost) in Chrome. Sign in with `owner@localai.test` and the `chat` password. Leave **Web Search** off for private work.
3. Open [operations](http://platform.localhost) with the separate `operator` password. Use **Run health check** to check all seven routes. A restart interrupts work on the selected service.

The initial passwords on the reference PC are in `%USERPROFILE%\LocalAI-Lab\host\access-deploy.json`. Keep them private. [Try the installed assistant](docs/operations.md#try-the-installed-assistant) for a first chat, follow-up, diagram and image. The acceptance VM and its separate test accounts are for disposable test data.

## Linux commands

From the installed Ubuntu working directory, use these commands for status and readiness. For a new installation follow the [operator guide](docs/operations.md) first.

```bash
cd "$HOME/src"
sudo ./scripts/status.sh
sudo ./scripts/check.sh
```

To recover one service use `sudo ./scripts/restart-images.sh llama-cpp`. To shut down, wait for active replies and images, then run `sudo systemctl poweroff` in the guest.

## Project documentation

- [Operator guide](docs/operations.md)
- [Architecture and data flow](docs/architecture.md)
- [Requirements](PROJECT_REQUIREMENTS.md)
- [Development history and next steps](CODEX.md)
- [Acceptance tests](tests/README.md)
- [Task and acceptance ledger](tasks.md)

Keep runtime data and secrets outside this directory. Use the Linux guest for all service commands.
