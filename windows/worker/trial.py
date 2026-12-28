"""W05 isolated Ubuntu lab. Exercise a fresh Windows run without assigning any route."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPSConnection
import json
import math
import os
from pathlib import Path
import secrets
import socket
import ssl
import struct
import sys
import tempfile
import time
from urllib.parse import urlencode
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/lib"), str(ROOT / "tests/integration")]
import benchmark
import compute
import job_gate
import windows_worker
import worker_client
from core import PORTS, Problem, locked, read_json, require, save, utc
from probes import address
import lab
from project import Project
from resources import usage


class Trial:
    def __init__(self, project, run):
        self.app = project
        self.run = run
        self.spec = read_json(project.state / "windows/worker.json")
        require(self.spec["installation"] == project.cfg["id"] and self.spec["mode"] == project.mode
                and self.spec["version"] == 1, "Unexpected lab identity")
        self.ip = windows_worker.bridge(project)
        keys = project.state / "routes/clients/windows-images"
        self.tls = ssl.create_default_context(cafile=str(keys / "ca.crt"))
        self.tls.load_cert_chain(keys / "client.crt", keys / "client.key")
        self.folder = Path(tempfile.mkdtemp(prefix="windows-handshake-", dir=project.state))
        print("Private trial evidence", self.folder, file=sys.stderr, flush=True)

    def send(self, ident, path, body=None, content="application/json"):
        headers = {"X-LocalAI-Run": self.run, "Content-Type": content, "Connection": "close"}
        if ident:
            headers["X-LocalAI-Request"] = ident
        peer = "worker-comfyui"
        conn = HTTPSConnection(peer, 22432, context=self.tls, timeout=90)
        try:
            with socket.create_connection((self.ip, 22432), timeout=90) as raw:
                conn.sock = self.tls.wrap_socket(raw, server_hostname=peer)
                conn.request("GET" if body is None else "POST", path, body, headers)
                response = conn.getresponse()
                data = response.read(16 * 1024 * 1024 + 1)
                require(response.status == 200 and len(data) <= 16 * 1024 * 1024,
                        f"Gateway returned {response.status}. Inspect the original job.")
                return data if path.startswith("/view?") else json.loads(data)
        finally:
            conn.close()

    def health(self):
        msg = self.send(None, "/localai/health")
        require(all(msg[k] == self.spec[k] for k in ("version", "installation", "contract", "mode", "device"))
                and msg["role"] == "comfyui" and msg["processor"] == "cuda" and msg["run"] == self.run
                and msg["ready"] is True, "Gateway did not attest this paired CUDA run")
        return msg

    def job(self, index, kind):
        ident = str(uuid4())
        graph = benchmark.image_graph(self.app.release, kind)
        marker = self.folder / (kind + ".json")
        save(marker, json.dumps({"run": self.run, "request": ident}))
        start = time.monotonic()
        digest = None
        if kind == "edit":
            control = benchmark.control()
            digest = sha256(control).hexdigest()
            name, boundary = ident + ".png", secrets.token_hex(16)
            form = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                    'Content-Type: image/png\r\n\r\n').encode() + control + f"\r\n--{boundary}--\r\n".encode()
            uploaded = self.send(ident, "/api/upload/image", form, "multipart/form-data; boundary=" + boundary)
            require(uploaded["name"] == name and uploaded["type"] == "input", "Unexpected upload scope")
            graph["10"]["inputs"]["image"] = name
        payload = json.dumps({"client_id": ident, "prompt": graph}).encode()
        require(self.send(ident, "/prompt", payload)["prompt_id"] == ident, "Wrong submission receipt")
        while True:
            require(time.monotonic() - start < 600, "Unconfirmed generation. Do not resubmit.")
            history = self.send(ident, "/history/" + ident).get(ident)
            if history:
                break
            time.sleep(0.5)
        require(history["status"]["completed"] and history["status"]["status_str"] == "success",
                "Generation failed on this worker")
        output, = history["outputs"]["9"]["images"]
        data = self.send(ident, "/view?" + urlencode(output))
        require(data.startswith(b"\x89PNG\r\n\x1a\n") and struct.unpack(">II", data[16:24]) == (512, 512),
                "Expected a 512x512 PNG")
        destination = self.folder / (kind + ".png")
        with destination.open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        stored = sha256(destination.read_bytes()).hexdigest()
        require(stored == sha256(data).hexdigest(), "Trial download is incomplete")
        receipt = self.send(ident, "/localai/request/" + ident)
        require(receipt["state"] == "downloaded" and receipt["run"] == self.run
                and receipt["request"] == receipt["prompt_id"] == ident and receipt["workflow"] == kind
                and receipt.get("inputSha256") == digest and receipt["outputSha256"] == stored
                and receipt["ordinal"] == index and math.isfinite(receipt["cudaMs"])
                and receipt["cudaMs"] > 0 and receipt["cudaConvolutions"] > 0, "Incomplete CUDA evidence")
        final = self.send(ident, "/localai/saved/" + ident, b"")
        require(final == {**receipt, "state": "saved"}, "Incomplete save acknowledgement")
        end = time.monotonic()
        save(marker, json.dumps(final))
        return {"case": kind, "totalS": round(end - start, 3), "cudaMs": receipt["cudaMs"],
                "cudaConvolutions": receipt["cudaConvolutions"], "bytes": len(data)}, (start, end)


def run_trial(args):
    project = Project(args.mode).existing()
    lab.guard(project)
    require(os.geteuid() == 0
            and compute.setting(project.cfg, "llama-cpp") == compute.choice()
            and compute.setting(project.cfg, "comfyui") == compute.choice()
            and worker_client.RUN.fullmatch(args.run)
            and not worker_client.paired_registry(project.state)["active"]
            and not job_gate.assignment(project), "Use a dedicated unassigned CPU lab and a fresh Windows run")
    trial = Trial(project, args.run)
    health = trial.health()
    require(not health["jobs"], "Worker already busy")
    print(json.dumps({"at": utc(), "startupS": health["startupS"], "gpu": health["gpu"]}), flush=True)
    cpu = address(project.containers()["traefik"]) if args.with_cpu_chat else None
    for index, kind in enumerate(("generate", "edit"), 1):
        with ThreadPoolExecutor(max_workers=2) as pool:
            image = pool.submit(trial.job, index, kind)
            chat = pool.submit(benchmark.text_job, cpu) if cpu else None
            free = usage()["MemAvailable"]
            peak = 0
            while not image.done():
                time.sleep(1)
                peak = max(peak, trial.health()["gpu"]["usedMiB"])
                free = min(free, usage()["MemAvailable"])
            result, interval = image.result()
            if chat:
                timing, times, _ = chat.result()
                result.update(chat=timing, overlapS=benchmark.overlap([interval, times]))
        require(not trial.health()["jobs"], "Worker did not report idle after the saved result")
        result.update(peakUsedMiB=peak, minAvailableMiB=free)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--mode", choices=PORTS, required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--with-cpu-chat", action="store_true")
    options = parser.parse_args()
    os.umask(0o077)
    try:
        with locked(options.mode):
            run_trial(options)
    except Problem as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit(f"Trial failed ({type(error).__name__}). Check original job before retrying.") from None
