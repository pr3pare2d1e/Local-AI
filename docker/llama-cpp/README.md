# Text and vision inference

The base Compose service passes an explicit model and matching projector, with one server slot, four threads, an 8192-token context, native Jinja tool calls and thinking disabled. The immutable container supports the VirtualBox guest’s reduced CPU feature set. Confirm with the startup and streamed inference checks after each change.

Only the Traefik provider entry point resolves `http://text.ai.test:8081/v1` for Open WebUI. The alias `local-assistant` stays independent of the model filename. Weights are read-only. This service has no chat volume or outbound network.

The default CPU command requests zero GPU layers. The [CUDA overlay](../docker-compose.cuda-text.yml) uses the linux/amd64 CUDA build of the same b13719 server, one physical device and explicit placement of both weights and projector on CUDA0. Automatic fitting is disabled. The operator selects the processor through the [terminal workflow](../../docs/operations.md#choosing-processors). Keep alias, Jinja tools, context, projector and reasoning settings aligned when updating either build.
