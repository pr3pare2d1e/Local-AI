# Working on LocalAI

Read PROJECT_REQUIREMENTS.md, CODEX.md and docs/operations.md before making changes. Preserve the owner’s data and the separation between the Windows checkout, Ubuntu working copy, trusted release, and runtime. Keep LF endings. Mark Bash entry points executable on Linux.

Use native Ubuntu and Docker Compose. Keep secrets, model weights, browser profiles, private logs, backups and machine images outside the project. Never publish provider ports or mount Docker control sockets in containers. Retain the independent operations login and exact action allowlist. Never run cleanup commands against unrelated projects.

Validate both Compose modes, run shell, Python and TypeScript checks, then test changed behavior in the guest. Record the VM, release, observed results and unresolved failures separately. Use synthetic data for repeatable tests. Changes to Open WebUI require new project isolation, transcript, tool and web-consent checks.
