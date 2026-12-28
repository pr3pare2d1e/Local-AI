FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS python
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 HOME=/tmp

# Reuse the hash-pinned dependency sets from the main installation.
FROM python AS gateway
WORKDIR /opt/gateway
COPY comfyui/requirements.lock /opt/requirements.lock
RUN awk '/^[^ ]/{keep=$0 ~ /^(aiohappyeyeballs|aiohttp|aiosignal|attrs|frozenlist|idna|multidict|pillow|propcache|typing-extensions|yarl)==/}keep' \
      /opt/requirements.lock >/opt/gateway.lock && \
    pip install --no-cache-dir --only-binary=:all: --require-hashes -r /opt/gateway.lock && pip check
COPY gpu/gateway.py gpu/images.py gpu/policy.py gpu/text.py ./
COPY comfyui/workflows /opt/workflows
USER 10001:10001
ENTRYPOINT ["python","-B","/opt/gateway/gateway.py"]

FROM python AS compiler
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev

FROM compiler AS profiler
ADD --checksum=sha256:92a3c8eda8d3a3a8f3de71e0acf4edb8be568b20792e5bf7618898a72ffd6d10 https://developer.download.nvidia.com/compute/cuda/repos/debian12/x86_64/cuda-crt-12-8_12.8.93-1_amd64.deb /opt/cuda-crt.deb
RUN dpkg-deb -x /opt/cuda-crt.deb /crt
COPY comfyui/torch.cuda.lock /opt/torch.lock
RUN awk '/^[^ ]/{keep=$0 ~ /^nvidia-cuda-(cupti|runtime)-cu12==/}keep' /opt/torch.lock >/opt/cuda.lock && \
    pip install --target /sdk --no-cache-dir --only-binary=:all: --require-hashes -r /opt/cuda.lock && \
    mkdir /observer && cp -L /sdk/nvidia/cuda_cupti/lib/libcupti.so.12 /observer
COPY gpu/observe_text.c /opt/
RUN gcc -shared -std=c11 -fPIC -Wall -Werror -O2 -I/sdk/nvidia/cuda_cupti/include \
      -I/sdk/nvidia/cuda_runtime/include -I/crt/usr/local/cuda-12.8/targets/x86_64-linux/include \
      /opt/observe_text.c /observer/libcupti.so.12 \
      -Wl,-z,defs -Wl,-rpath,/opt/observer -o /observer/launches.so

FROM ghcr.io/ggml-org/llama.cpp@sha256:d3ec29dc40f5b94348fe421ca02b5940ee85ad63e268d6823c587cd56d52ee65 AS text
COPY --from=profiler /observer /opt/observer
COPY gpu/run-text.sh /opt/
USER 10001:10001
ENTRYPOINT ["/bin/sh", "/opt/run-text.sh"]

FROM python AS images
WORKDIR /opt/comfy
ENV OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=2 HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
COPY comfyui/requirements.lock comfyui/torch.cuda.lock /opt/
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --only-binary=:all: --require-hashes --retries 6 --timeout 180 \
      -r /opt/requirements.lock -r /opt/torch.cuda.lock && pip check
ADD --checksum=sha256:c191c43fdf60f40005f546c9a7c4e140a576fc6e655269049ab58264eaba80cb https://codeload.github.com/Comfy-Org/ComfyUI/tar.gz/refs/tags/v0.50.0 /tmp/comfy.tar.gz
RUN tar -xzf /tmp/comfy.tar.gz --strip-components=1 -C /opt/comfy && rm /tmp/comfy.tar.gz && \
    groupadd --gid 10001 comfy && useradd --no-log-init --uid 10001 --gid 10001 \
      --home-dir /work --no-create-home --shell /usr/sbin/nologin comfy && \
    install -d -o 10001 -g 10001 /work input output temp user && \
    ln -s /models/current/sd_turbo.safetensors models/checkpoints/sd_turbo.safetensors
COPY gpu/observe_images.py /opt/
USER 10001:10001
ENTRYPOINT ["python","-B","/opt/observe_images.py"]
