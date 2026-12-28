"""TEST ONLY. A dedicated Windows lab's mTLS health peer. Never processes images.

Change simulation-state.txt in the paired lab directory to select a test state.
Use stop to exit before the real launcher starts. This program neither reads a
signing key nor generates receipts or starts a connector.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import socket
import ssl
import time


STATES = {"ready", "busy", "wrong-run", "wrong-device", "wrong-contract", "wrong-mode",
          "not-ready", "out-of-memory", "stale", "disconnected", "stop"}
ACKS = {b"POST /localai/assigned HTTP/1.1": "assigned",
        b"POST /localai/drain HTTP/1.1": "draining"}
DENIED = ("403 Forbidden", {"error": "Simulation allows no image requests"})
ENDPOINT = ("127.0.0.1", 22433)


def other(value):
    return value[:-1] + ("0" if value[-1] != "0" else "1")


def health(spec, run, state):
    result = {name: spec[name] for name in ("installation", "device", "mode", "version", "contract")}
    result.update(role="comfyui", processor="cuda", run=run, jobs=int(state == "busy"),
                  sampleMs=time.time_ns() // 1_000_000,
                  ready=state in {"ready", "busy"} or state.startswith("wrong-"),
                  gpu={"name": "SIMULATED GPU - LAB ONLY", "driver": "SIMULATED", "totalMiB": 8192,
                       "usedMiB": 1024, "freeMiB": 7168, "temperature": None, "utilization": None})
    if state == "stale":
        result.update(sampleMs=result["sampleMs"] - 120000, ready=True)
    elif state == "wrong-mode":
        result["mode"] = "dev" if spec["mode"] != "dev" else "deploy"
    elif state.startswith("wrong-"):
        field = state[6:]
        result[field] = other(result[field])
    elif state == "out-of-memory":
        result["issue"] = "out_of_memory"
    return result


def reply(raw, spec, run, state):
    """Only three exact, bodyless requests. No content, paths or headers are logged."""
    if state not in STATES or state in {"disconnected", "stop"}:
        return DENIED
    line, *headers = raw.split(b"\r\n")
    fields = {}
    for header in headers:
        name, colon, value = header.partition(b":")
        if not colon or not re.fullmatch(rb"[A-Za-z0-9-]+", name) or name.lower() in fields:
            return DENIED
        fields[name.lower()] = value.strip()
    if b"transfer-encoding" in fields or fields.get(b"content-length", b"0") != b"0":
        return DENIED
    if line == b"GET /localai/health HTTP/1.1":
        return "200 OK", health(spec, run, state)
    if (line in ACKS and state == "ready" and fields.get(b"x-localai-run") == run.encode("ascii")
            and b"x-localai-request" not in fields):
        return "200 OK", {"run": run, "state": ACKS[line]}
    return DENIED


def lab(args):
    root = args.root.resolve(strict=True)
    if (os.name != "nt" or not args.dedicated_lab or not args.root.is_absolute()
            or root.parent != Path.home() / "LocalAI-Lab" or root != args.root
            or Path(__file__).resolve().parents[2] in root.parents
            or os.path.lexists(root / "launcher/assignment.json")):
        raise ValueError("Use a dedicated Windows lab pairing with no real assignment")
    spec = json.loads((root / "worker.json").read_text(encoding="utf-8"))
    if (spec["mode"] != args.mode or spec["installation"] != args.installation or spec["version"] != 1
            or not re.fullmatch("[0-9a-f]{24}", args.installation) or not re.fullmatch("[0-9a-f]{32}", args.run)
            or not re.fullmatch("[0-9a-f]{64}", spec["contract"])
            or not re.fullmatch(r"GPU-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", spec["device"])):
        raise ValueError("Wrong lab identity or mode")
    return root, spec


def current(root):
    if os.path.lexists(root / "launcher/assignment.json"):
        return "stop"
    path = root / "simulation-state.txt"
    try:
        if path.is_symlink() or path.stat().st_size > 64:
            return "stop"
        state = path.read_text(encoding="ascii").strip()
        return state if state in STATES else "disconnected"
    except FileNotFoundError:
        return "disconnected"
    except (OSError, UnicodeError):
        return "disconnected"


async def serve(args):
    root, spec = lab(args)
    gateway = root / "gateway"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=gateway / "ca.crt")
    context.load_cert_chain(gateway / "server.crt", gateway / "server.key")

    async def handle(reader, writer):
        try:
            cert = writer.get_extra_info("peercert") or {}
            if ("DNS", "consumer-comfyui") not in cert.get("subjectAltName", ()):
                return
            if current(root) in {"disconnected", "stop"}:
                return
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 4)
            status, result = reply(raw[:-4], spec, args.run, current(root))
            data = json.dumps(result).encode("ascii")
            head = (f"HTTP/1.1 {status}\r\nContent-Length: {len(data)}\r\n"
                    "Content-Type: application/json\r\nConnection: close\r\n\r\n")
            writer.write(head.encode("ascii") + data)
            await asyncio.wait_for(writer.drain(), 4)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()

    # Keep the exclusive bind while simulating an outage. Each connection
    # closes before a response. A real disconnect can be tested by exiting.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(ENDPOINT)
        listener.setblocking(False)
        server = await asyncio.start_server(handle, sock=listener, ssl=context, ssl_handshake_timeout=4, limit=8192)
    except BaseException:
        listener.close()
        raise
    previous = None
    async with server:
        while True:
            state = current(root)
            if state == "stop":
                return
            if state != previous:
                print("SIMULATED lab health only", state, flush=True)
                previous = state
            await asyncio.sleep(0.25)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--mode", choices=["dev", "deploy", "restore"], required=True)
    parser.add_argument("--installation", required=True)
    parser.add_argument("--run", required=True)
    asyncio.run(serve(parser.parse_args()))
