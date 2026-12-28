#!/bin/sh
set -eu
umask 077
run=$(tr -d '-' </proc/sys/kernel/random/uuid)
[ "${#run}" -eq 32 ]
(
  cd /models/current
  sha256sum --check --strict SHA256SUMS
)
set -- /models/current/Qwen*.gguf
[ "$#" -eq 1 ] && [ -f "$1" ] && [ -f /models/current/mmproj-F16.gguf ] || exit 1
{
  printf '%s\n' "$run"
  sha256sum /models/current/manifest.json | cut -d ' ' -f 1
  date +%s.%N
  nvidia-smi --query-gpu=uuid,driver_version,name,memory.total --format=csv,noheader,nounits
} >/run/evidence/identity.tmp
[ "$(wc -l </run/evidence/identity.tmp)" -eq 4 ]
mv /run/evidence/identity.tmp /run/evidence/identity
export LOCALAI_ENGINE="$run" CUDA_INJECTION64_PATH=/opt/observer/launches.so
exec /app/llama-server --model "$1" --mmproj /models/current/mmproj-F16.gguf \
  --alias local-assistant --host 0.0.0.0 --port 8080 --offline --no-warmup \
  --jinja --reasoning off --chat-template-kwargs '{"enable_thinking":false}' \
  --parallel 1 --threads 4 --threads-batch 4 --poll 0 --poll-batch 0 --ctx-size 8192 \
  --n-gpu-layers 999 --device CUDA0 --split-mode none --fit off --mmproj-offload --mmproj-device CUDA0
