#!/usr/bin/env bash
# Test the installed policy without starting the application or attaching a volume.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
[[ $# == 1 && $1 =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'Pass a verified local Open WebUI image ID.' >&2; exit 2; }
test "$(docker image inspect --format '{{.Id}}' "$1")" = "$1"
tar -cf - scripts/test/tool_policy.py scripts/test/webui_policy.py | docker run --pull never --rm -i \
    --network none --read-only --log-driver none --user 10001:10001 --memory 128m --cpus 1 \
    --label com.docker.compose.project=localai-policy-test --label com.docker.compose.service=fixture \
    --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:uid=10001,gid=10001,mode=0700,size=4m \
    --entrypoint /bin/sh "$1" -c 'cd /tmp && tar xf - && python -IB scripts/test/webui_policy.py'
