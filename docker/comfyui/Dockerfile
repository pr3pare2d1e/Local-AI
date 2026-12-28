FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=2 \
    HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 HOME=/work
WORKDIR /opt/comfy
COPY requirements.lock /opt/requirements.lock
ARG PROCESSOR=cpu
COPY torch.${PROCESSOR}.lock /opt/torch.lock
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --only-binary=:all: --require-hashes --retries 6 --timeout 180 -r /opt/requirements.lock -r /opt/torch.lock && \
    pip check && python -c "import os, torch; assert torch.version.cuda == {'cpu':None, 'cuda':'12.8'}[os.environ['PROCESSOR']]"
ADD --checksum=sha256:c191c43fdf60f40005f546c9a7c4e140a576fc6e655269049ab58264eaba80cb https://codeload.github.com/Comfy-Org/ComfyUI/tar.gz/refs/tags/v0.50.0 /tmp/comfy.tar.gz
RUN tar -xzf /tmp/comfy.tar.gz --strip-components=1 -C /opt/comfy && rm /tmp/comfy.tar.gz && \
    groupadd --gid 10001 comfy && useradd --no-log-init --uid 10001 --gid 10001 \
    --home-dir /work --no-create-home --shell /usr/sbin/nologin comfy && \
    install -d -o 10001 -g 10001 /work input output temp user
USER 10001:10001
RUN python -c "import getpass, torch; assert getpass.getuser() == 'comfy' and torch.ones(2).sum().item() == 2"
# Store the diffusion weights in half precision. ComfyUI casts layers for this
# CPU at execution time. Keep full precision for the VAE.
ENTRYPOINT ["python", "main.py", "--listen", "0.0.0.0", "--port", "8188", "--fp16-unet", "--offline", "--disable-all-custom-nodes", "--disable-manager-ui", "--disable-metadata", "--cache-none", "--user-directory", "/work/user", "--input-directory", "/work/input", "--output-directory", "/work/output", "--temp-directory", "/work/temp", "--disable-auto-launch"]
CMD ["--cpu"]
