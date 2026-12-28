"""One manually prepared cold process, a separate warm-up and measured warm trials.

Repeat for each case and process. Only the VM's CPU ComfyUI can be restarted here.
Images are saved to a private synthetic lab folder, never to an owner conversation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import hashlib
from http.client import HTTPConnection
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import struct
import sys
import tempfile
import time
from urllib.parse import urlencode
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/lib"), str(ROOT / "tests/integration"), str(ROOT / "docker/open-webui")]
import benchmark
import compute
import job_gate
import remote
from localai_jobs import Job
import windows_worker as windows
import worker_client
from core import PORTS, Problem, locked, read_json, require, utc
from probes import address, report
from processor import idle, installed
import lab
from project import Project
from resources import usage

TEXT, IMAGE = compute.ROLES
CASES = ("generate", "edit", "recolor", "combined")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepared(project, case, gpu):
    """Require the reviewed code, model revisions, workflow and paired installation."""
    installed(project)
    manifest = read_json(project.applied)
    require(manifest["compute"] == compute.selected(project.cfg), "Check the installed inference selection")
    require(compute.setting(project.cfg, TEXT) == compute.choice() and
            (gpu or compute.setting(project.cfg, IMAGE) == compute.choice()),
            "Select local CPU chat and local CPU or external Windows images")
    require(report(project, True)["healthy"], "Start with healthy providers")
    control = digest(benchmark.control())
    inputs = {"chat": benchmark.TEXT_INPUT, "control": control, "images": benchmark.PICTURE,
              "edit": benchmark.EDIT, "seed": 77, "model": manifest["model"],
              "chatRevision": manifest["modelRevision"], "imageRevision": manifest["imageRevision"],
              "workflows": manifest["workflows"]}
    return {"inputs": digest(json.dumps(inputs, sort_keys=True).encode()), "control": control,
            "installation": digest(project.cfg["id"].encode()), "release": manifest["release"],
            "selection": manifest["compute"], "case": case}


def process(project, gpu):
    if gpu:
        if compute.remote(project.cfg, IMAGE):
            data = remote.request(project, IMAGE)
            generation = remote.validate_health(project, IMAGE, data)
            require(job_gate.assignment(project) == "remote" and not data["jobs"],
                    "Expected an idle private image worker")
            return generation, data["startupS"]
        data = windows.request(project)
        row = windows.validate_health(project, data)
        require(row == worker_client.paired_registry(project.state)["active"] and row["run"] == job_gate.assignment(project)
                and not data["jobs"], "Expected an idle assigned Windows worker")
        return row["run"], data["startupS"]
    require(job_gate.assignment(project) is None, "Check the local CPU assignment")
    idle(project.containers()[IMAGE], IMAGE)
    start = time.monotonic()
    with redirect_stdout(sys.stderr):
        project.restart([IMAGE])
    item = project.containers()[IMAGE]
    return digest((item["Id"] + item["State"]["StartedAt"]).encode())[:32], time.monotonic() - start


def store(folder, name, data):
    path = folder / name
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    stored = digest(path.read_bytes())
    require(stored == digest(data), "Synthetic file failed verification")
    return stored


def image_job(project, ip, folder, case, run, ordinal, journal):
    ident = journal.request if journal else str(uuid4())
    graph = benchmark.image_graph(project.release, case)
    edited = case in ("edit", "recolor")
    source = benchmark.control() if edited else None

    def send(path, body=None, content="application/json"):
        # Go through the same private Traefik route on both paths. Never retry a POST.
        headers = {"Host": "images.ai.test", "Content-Type": content, "Connection": "close"}
        if journal:
            headers.update({"X-LocalAI-Run": run, "X-LocalAI-Request": ident})
        connection = HTTPConnection(ip, 8081, timeout=90)
        try:
            connection.request("GET" if body is None else "POST", path, body, headers)
            response = connection.getresponse()
            data = response.read(16 * 1024 * 1024 + 1)
            require(response.status == 200 and len(data) <= 16 * 1024 * 1024, "Check original worker")
            return data if path.startswith("/view?") else json.loads(data)
        finally:
            connection.close()

    start = time.monotonic()
    if edited:
        filename = ident + ".png"
        boundary = secrets.token_hex(16)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\n'
                'Content-Type: image/png\r\n\r\n').encode() + source + f"\r\n--{boundary}--\r\n".encode()
        if journal:
            journal.record("uploading")
        item = send("/api/upload/image", body, "multipart/form-data; boundary=" + boundary)
        require(item["name"] == filename and item["type"] == "input" and not item["subfolder"],
                "Invalid test upload")
        graph["10"]["inputs"]["image"] = filename
        if journal:
            journal.record("uploaded")
    if journal:
        journal.record("submitting")
    prompt = send("/prompt", json.dumps({"prompt": graph, "client_id": ident}).encode())["prompt_id"]
    require(str(UUID(prompt)) == prompt and UUID(prompt).version == 4, "Unverified prompt ID")
    if journal:
        journal.prompt_id = prompt
        journal.record("accepted")
    while True:
        require(time.monotonic() - start < 2700, "Unresolved prompt. Check the original worker")
        history = send("/history/" + prompt).get(prompt)
        if history:
            break
        time.sleep(0.25)
    status = history["status"]
    require(status["completed"] is True and status["status_str"] == "success", "Failed synthetic job")
    output, = history["outputs"]["9"]["images"]
    require(output["type"] == "output" and output["subfolder"] == "", "Unexpected image path")
    if journal:
        journal.record("saving")
    image = send("/view?" + urlencode(output))
    require(image.startswith(b"\x89PNG\r\n\x1a\n") and struct.unpack(">II", image[16:24]) == (512, 512),
            "Expected a 512 x 512 PNG")
    file_id = str(uuid4())
    saved = store(folder, file_id + ".png", image)
    end = time.monotonic()
    receipt = None
    if journal:
        check = send("/localai/request/" + ident)
        require(check["state"] == "downloaded" and check["run"] == run and check["request"] == ident
                and check["prompt_id"] == prompt and check["outputSha256"] == saved,
                "Unverified download")
        journal.file_id = file_id
        journal.record("saved")
        receipt = send("/localai/saved/" + ident, b"")
        require(receipt == {**check, "state": "saved"}, "Gateway did not acknowledge this saved result")
        journal.clear()
        require(receipt["workflow"] == ("generate" if case == "combined" else case)
                and receipt.get("inputSha256") == (digest(source) if edited else None)
                and math.isfinite(receipt["cudaMs"]) and receipt["cudaMs"] > 0
                and receipt["cudaConvolutions"] > 0 and type(receipt["ordinal"]) is int
                and receipt["ordinal"] > 0 and (ordinal is None or receipt["ordinal"] == ordinal),
                "Unverified cold process, input or CUDA activity")
    result = {"totalS": round(end-start, 6), "outputBytes": len(image), "sha256": digest(image),
              "storedSha256": saved, "file": file_id, "size": [512, 512]}
    return result, (start, end), {"request": ident, "prompt_id": prompt, "receipt": receipt}


def measure(project, folder, case, run, ordinal, gpu, fd):
    items = project.containers()
    ip = address(items["traefik"])
    local = [role for role in benchmark.JOBS[case] if not gpu or role != IMAGE]
    for role in local:
        idle(items[role], role)
    initial = {role: benchmark.sample(items[role])[0] for role in local}
    peaks = {role: {"cpuSeconds": None, "ramMiB": None} for role in benchmark.JOBS[case]}
    available, disk = usage()["MemAvailable"], shutil.disk_usage(folder).free
    last, delay = time.monotonic(), 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        journal = Job(fd, run, job_gate.prepare(project)) if gpu else None
        image = pool.submit(image_job, project, ip, folder, case, run, ordinal, journal)
        chat = pool.submit(benchmark.text_job, ip) if case == "combined" else None
        while True:
            available = min(available, usage()["MemAvailable"])
            disk = min(disk, shutil.disk_usage(folder).free)
            for role in local:
                cpu, ram = benchmark.sample(items[role])
                peaks[role].update(ramMiB=max(peaks[role]["ramMiB"] or 0, ram),
                                   cpuSeconds=round((cpu - initial[role])/1e6, 3))
            if gpu:
                if compute.remote(project.cfg, IMAGE):
                    health = remote.request(project, IMAGE)
                    generation = remote.validate_health(project, IMAGE, health)
                else:
                    health = windows.request(project)
                    generation = windows.validate_health(project, health)["run"]
                require(generation == run, "GPU assignment changed")
                metrics = worker_client.safe_metrics(health.get("gpu")) or {}
                for key in ("usedMiB", "temperature", "utilization"):
                    value = metrics.get(key)
                    peaks[IMAGE].setdefault(key, None)
                    if value is not None:
                        peaks[IMAGE][key] = max(value, peaks[IMAGE][key] or 0)
            now = time.monotonic()
            delay, last = max(delay, now - last), now
            if image.done() and (not chat or chat.done()):
                break
            time.sleep(0.5)
        timing, interval, proof = image.result()
        row = {"timing": {IMAGE: timing}, **proof, "sampled": peaks, "minAvailableMiB": available,
               "minFreeDiskMiB": disk // 1048576, "maxSampleGapS": round(delay, 3)}
        if chat:
            chat_timing, chat_interval, text = chat.result()
            store(folder, timing["file"] + ".txt", text)
            row["timing"][TEXT] = chat_timing
            row["requestOverlapS"] = benchmark.overlap([interval, chat_interval])
    return row


def run_trials(args):
    project = Project(args.mode).existing()
    require(project.mode == "deploy", "Use the disposable deploy installation")
    target = lab.guard(project)
    gpu = compute.external(project.cfg)
    fixed = dict(prepared(project, args.case, gpu), lab=target)
    folder = Path(tempfile.mkdtemp(prefix="windows-benchmark-", dir=project.state))
    print("Private synthetic outputs:", folder, file=sys.stderr, flush=True)
    with job_gate.hold(project):
        run, startup = process(project, gpu)
        require(math.isfinite(startup) and startup > 0, "Missing cold process startup evidence")
        fd = os.open(job_gate.prepare(project), os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for ordinal, phase in enumerate(["cold-process", "warm-up"] + ["warm"] * args.warm, 1):
                info = {**fixed, "time": utc(), "run": run, "ordinal": ordinal, "phase": phase,
                        "startupS": startup if ordinal == 1 else None}
                try:
                    row = measure(project, folder, args.case, run, ordinal, gpu, fd)
                except Exception as error:
                    print(json.dumps({**info, "error": type(error).__name__}), flush=True)
                    raise
                print(json.dumps({**info, **row}, allow_nan=False), flush=True)
        finally:
            os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=PORTS, required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("--case", choices=CASES, required=True)
    parser.add_argument("--warm", type=int, choices=range(1, 11), default=1)
    options = parser.parse_args()
    try:
        with locked(options.mode):
            run_trials(options)
    except Problem as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit(f"Trial failed ({type(error).__name__}). Inspect the original job before retrying.") from None
