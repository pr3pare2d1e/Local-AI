#!/usr/bin/env bash
# Test the HTTPS gateway against a synthetic provider inside an already verified image.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
if [[ $# != 1 || ! $1 =~ ^sha256:[0-9a-f]{64}$ ]]; then
    printf '%s\n' 'Pass the verified local ComfyUI image ID, including sha256:.' >&2
    exit 2
fi
test "$(docker image inspect --format '{{.Id}}' "$1")" = "$1"
tar -cf - windows/worker/test_gateway.py windows/worker/gateway.py \
    docker/gpu docker/comfyui/workflows | docker run --pull never --rm -i --network none --read-only \
    --cpus 1 --memory 256m \
    --label com.docker.compose.project=localai-gateway-test --label com.docker.compose.service=fixture \
    --log-driver none --cap-drop ALL --security-opt no-new-privileges --user 10001:10001 \
    --tmpfs /tmp:uid=10001,gid=10001,mode=0700,size=12m --entrypoint /bin/sh "$1" \
    -c 'cd /tmp && tar xf - && python -IB docker/gpu/test_gateway.py -v && python -IB windows/worker/test_gateway.py -v'
