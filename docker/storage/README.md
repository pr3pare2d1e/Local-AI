# GPU worker model storage

The Windows lab uses a private [SeaweedFS 4.59](https://github.com/seaweedfs/seaweedfs/releases/tag/4.59) container and an nginx TLS endpoint. Both are built from [Dockerfile](Dockerfile). Only a one-time seeder and two one-shot model loaders need access to this Docker network. No storage port, dashboard, Docker socket or Windows service is required. The worker engines mount the persistent caches read-only. Ubuntu retains its independent CPU copies.

## Prepare

Use Docker Desktop with the WSL 2 Linux engine. Run from the project root with a private copy of [gpu/example.conf](../gpu/example.conf) outside the checkout and OneDrive. Set `GPU_SECRETS` to an **existing empty directory** limited to the operator. Keep the secret files on private storage. Set `MODEL_SEED_DIR` to an existing private directory containing only the selected model files. Use absolute paths. Leave `MODEL_STORAGE_URL=https://models:8333` for the integrated store.

Use the current Ubuntu model directory layout. See [the 2B model](../../models/alternative.json) and [the SD-Turbo and 0.8B models](../../models/manifest.json) for exact revisions, sizes, digests and licensing information. For the default `MODEL_TEXT_VARIANT=alternative`, prepare these inputs.

```text
text/f6d5376be1edb4d416d56da11e5397a961aca8ae/Qwen3.5-2B-Q4_K_M.gguf
text/f6d5376be1edb4d416d56da11e5397a961aca8ae/mmproj-F16.gguf
image/b261bac6fd2cf515557d5d0707481eafa0485ec2/sd_turbo.safetensors
```

Copy just those verified files. Store the SD-Turbo model once per installation and the text model and matching projector under their exact revision. Keep the original Ubuntu files. Never seed the embedding model, application data, uploads, user prompts or private credentials. Allow room for the source files, object store, caches, image layers and staging copies. Check free Windows commit capacity, host RAM and Docker disk space before building or transferring. Run large transfers separately from inference.

## Run the storage setup

Replace the example path with your private configuration. Run each command separately, check its result and stop on any failure. The first command after validation creates fresh credentials and refuses to modify an occupied directory.

```powershell
$gpu = @('compose', '--env-file', 'C:/LocalAI/private/gpu.conf', '-f', 'docker/compose.gpu.yml')
docker @gpu --profile setup --profile seed config --quiet
docker @gpu --profile setup run --build --rm init-secrets
docker @gpu up -d --build --wait models seaweed
docker @gpu --profile seed run --build --rm seed-models
docker @gpu run --build --rm load-text audit text
docker @gpu run --build --rm load-images audit image
docker @gpu run --rm load-text
docker @gpu run --rm load-images
```

The seeder checks **all** source digests before contacting storage, creates the dedicated bucket when absent, uploads 8 MiB parts in order and verifies every object by reading it back. Run it only to populate or refresh the dedicated lab store. The audit commands require both models to be present. They check authorized access, denial of anonymous and cross-role reads and denial of multipart writes. Avoid generating an operator credential for each restart. The seed key has administrative privileges on this bucket and must stay away from the engines and loaders.

The generator creates client credentials in `ubuntu/`, two role-specific server identities in `text/` and `images/`, and independent storage credentials in `storage/`. Copy only the Ubuntu client material to the guest. Never package generated files. Issuer keys exist only during setup on tmpfs. The leaf certificates expire in 365 days. To rotate, drain the workers first and create new credentials in a new empty directory. Re-establish trust on Ubuntu, update the server identities, recreate services with the new mount paths and verify the installation before retiring old credentials. Preserve the old credentials for rollback until that verification succeeds.

## Updates and recovery

Stop the affected worker and gateway when idle before changing its pinned model. Update the approved worker configuration together with the manifest and seed the corresponding files. The loader reuses byte-identical files, verifies the entire set and changes the `current` link atomically. A failed fetch keeps the existing selection. A missing or corrupt file with storage offline blocks that worker. A valid cache requires no contact with S3. An ordinary restart still checks the engine files.

Keep the previous set until the replacement passes the real GPU tests. Then run the matching approval command for the tested role. It rechecks the active set and removes superseded cache sets from the one mounted volume.

```powershell
docker @gpu run --rm load-text approve text
docker @gpu run --rm load-images approve image
```

To check offline recovery on an isolated lab, stop only `seaweed` after both caches are verified. Repeat both loader commands and confirm cache hits. Start `seaweed` again before any fetch. Use `docker @gpu stop` on an idle stack to preserve the volumes. Do not use a volume purge for normal shutdown.

## Portability and tests

The bundled internal network reaches the local TLS endpoint only. For a future private S3 deployment provide a verified HTTPS storage endpoint, matching CA, private routing, region and bucket, and replace the lab keys with narrowly scoped AWS role credentials. Retain the same role/revision/filename object keys. The local seed command is for this dedicated lab only. This Compose setup neither provisions nor tests AWS.

Run `python3 -B docker/storage/test_storage.py` with OpenSSL on Ubuntu for synthetic cache, access configuration, certificate and multipart tests. It needs no GPU or cloud service. Test the running API separately with the two audit commands above.
