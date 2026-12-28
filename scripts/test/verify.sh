#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
if [[ -f SOURCE.sha256 ]]; then
  python3 -IB scripts/lib/source.py
fi
python3 -IB scripts/test/sources.py
shellcheck scripts/*.sh scripts/test/*.sh scripts/relay/*.sh scripts/maintenance/*.sh tests/integration/*.sh docker/gpu/*.sh
python3 -IB scripts/test/unit.py
python3 -IB scripts/test/lab_identity.py
python3 -IB scripts/test/processors.py
python3 -IB scripts/test/remote_workers.py
python3 -B docker/storage/test_storage.py
python3 -IB docker/gpu/test_compose.py
python3 -IB scripts/test/image_jobs.py
python3 -IB scripts/test/windows_worker.py
python3 -IB scripts/test/windows_benchmark.py
python3 -IB scripts/test/archives.py
python3 -IB runner/test_runner.py
for mode in dev deploy; do
  docker compose --env-file docker/.env.example -f docker/docker-compose.yml \
    -f "docker/docker-compose.$mode.yml" config --quiet
  printf 'Validated %s Compose configuration\n' "$mode"
done
python3 -IB scripts/test/compose.py
for service in backend frontend; do
  docker build --target production --progress plain "$service"
done
