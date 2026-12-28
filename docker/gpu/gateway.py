"""Shared mTLS entry point. No forwarding of client credentials or arbitrary URLs."""
import hashlib
import ipaddress
import json
import logging
import os
import re
import ssl
import sys
import time
from pathlib import Path
from uuid import uuid4

from aiohttp import web
from policy import check, pairs, read_workflows


def validate_binding(value):
    # Compose requires an explicit address. Do not serve on a wildcard, a
    # public address, or the guest NAT subnet even if supplied accidentally.
    address = ipaddress.IPv4Address(value)
    check(any(address in ipaddress.IPv4Network(prefix)
              for prefix in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
    check(address not in ipaddress.IPv4Network("10.0.2.0/24"))


def configuration(role, directory=Path("/run/tls"), folder=Path("/models/current")):
    spec = json.loads((directory / "worker.json").read_bytes(), object_pairs_hook=pairs)
    check(role in {"comfyui", "llama-cpp"} and spec["role"] == role)
    check(spec["version"] == 1 and spec["mode"] in {"deploy", "dev", "restore"})
    check(re.fullmatch("[0-9a-f]{24}", spec["installation"]))
    check(re.fullmatch("[0-9a-f]{64}", spec["contract"]))
    check(re.fullmatch(r"GPU-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", spec["device"]))
    raw = (folder / "manifest.json").read_bytes()
    manifest = json.loads(raw, object_pairs_hook=pairs)
    spec["cacheDigest"] = hashlib.sha256(raw).hexdigest()
    check(spec["files"] == manifest["files"])
    if role == "comfyui":
        check(set(spec["files"]) == {"sd_turbo.safetensors"})
    else:
        check("mmproj-F16.gguf" in spec["files"] and len(spec["files"]) == 2)
    for name, (size, digest) in spec["files"].items():
        check(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", name))
        path = folder / name
        check(not path.is_symlink() and path.is_file() and path.stat().st_size == size)
        with path.open("rb") as f:
            check(hashlib.file_digest(f, "sha256").hexdigest() == digest)
    return spec


def authorize(request, spec, run):
    peer = request.transport.get_extra_info("peercert") or {}
    check([name for group in peer.get("subject", ()) for key, name in group if key == "commonName"]
          == ["localai-ubuntu"])
    check(not request.headers.get("Content-Encoding") and len(request.raw_path) <= 512)
    check(not request.path.startswith("/api/localai/"))
    if request.method == "GET" and request.path == "/localai/health":
        return
    check(request.headers.getall("X-LocalAI-Contract", []) == [spec["contract"]])
    # Control operations and image receipts must always name the current run.
    required = request.path.startswith(("/localai/", "/api/localai/"))
    check(request.headers.getall("X-LocalAI-Run", [] if required else [run]) == [run])


def proof(run, request, kind, operations):
    check(operations > 0)
    return {"run": run, "request": request, "kind": kind, "operations": operations,
            "atMs": time.time_ns() // 1_000_000}


def main(role):
    validate_binding(os.environ["GPU_BIND_IP"])
    logging.disable(logging.CRITICAL)
    spec = configuration(role)
    run = uuid4().hex
    if role == "comfyui":
        import images
        service = images.Gateway(spec, run, read_workflows("/opt/workflows", spec["workflows"]))
        limit = images.LIMIT + images.MIB
    else:
        import text
        service = text.Gateway(spec, run)
        limit = text.LIMIT
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile="/run/tls/ca.pem")
    ctx.load_cert_chain("/run/tls/server.pem", "/run/tls/server.key")
    ctx.verify_mode = ssl.CERT_REQUIRED
    app = web.Application(client_max_size=limit, handler_args={"auto_decompress": False})
    app.cleanup_ctx.append(service.clients)
    app.router.add_route("*", "/{path:.*}", service.handle)
    web.run_app(app, host="0.0.0.0", port=8443, ssl_context=ctx, access_log=None)


if __name__ == "__main__":
    main(sys.argv[1])
