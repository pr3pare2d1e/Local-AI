FROM ghcr.io/open-webui/open-webui:v0.14.3@sha256:49abb55aed2a250949a39c37078a997b8ab3df6a4dee1affc3e52f706349d076
WORKDIR /app/backend
COPY open-webui/ /opt/localai/
COPY comfyui/workflows/ /opt/localai/workflows/
RUN python /opt/localai/scope.py && python -m py_compile /opt/localai/start.py
ENTRYPOINT ["python", "/opt/localai/start.py"]
CMD []
