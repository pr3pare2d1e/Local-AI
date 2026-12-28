"""Fixed-input private inference benchmark. Uses synthetic data on a dedicated lab only."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import struct
import sys
import tempfile
import time
from urllib.parse import urlencode
import zlib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "scripts/lib"), str(HERE)]
import compute
from core import PORTS, locked, read_json, require, utc
from probes import address, report
from processor import idle
import lab
from project import Project
from resources import usage

TEXT, IMAGE = compute.ROLES
TEXT_INPUT = "What is the capital of Japan? Start with the name, then give three short facts about it."
VISION_INPUT = "What color and shape are shown? Answer in two words."
PICTURE = "A small yellow sailboat on a calm blue lake, sunny day, watercolor."
EDIT = "A bright blue circle centered on a pure white background."
JOBS = {"chat": (TEXT,), "vision": (TEXT,), "generate": (IMAGE,), "edit": (IMAGE,),
        "recolor": (IMAGE,), "combined": (TEXT, IMAGE)}


def control():
    """Build a deterministic red circle PNG using just the Ubuntu standard library."""
    def block(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    rows = bytearray()
    for y in range(256):
        rows.append(0)
        for x in range(256):
            rows.extend(b"\xff\0\0" if (x-128)**2 + (y-128)**2 <= 78**2 else b"\xff\xff\xff")
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0))
            + block(b"IDAT", zlib.compress(rows)) + block(b"IEND", b""))


def fetch(ip, role, path, body=None, content_type="application/json", timeout=1800, request_id=None):
    # One submission. A timeout is not evidence that the job was rejected.
    host = "text.ai.test" if role == TEXT else "images.ai.test"
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    conn = HTTPConnection(ip, 8081, timeout=timeout)
    try:
        headers = {"Host": host, "Content-Type": content_type, "Connection": "close"}
        if request_id:
            headers["X-LocalAI-Request"] = request_id
        conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        require(response.status == 200, f"Provider returned {response.status}. Check the job before retrying.")
        return conn, response
    except Exception:
        conn.close()
        raise


def read(ip, role, path, body=None, **kwargs):
    conn, response = fetch(ip, role, path, body, **kwargs)
    try:
        data = response.read(16*1024*1024)
        return data if path.startswith("/view?") else json.loads(data)
    finally:
        conn.close()


def text_job(ip, vision=False, request_id=None):
    content = TEXT_INPUT
    if vision:
        url = "data:image/png;base64," + base64.b64encode(control()).decode()
        content = [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": VISION_INPUT}]
    data = {"model": "local-assistant", "temperature": 0, "seed": 77, "max_tokens": 80,
            "stream": True, "stream_options": {"include_usage": True}, "cache_prompt": False,
            "messages": [{"role": "user", "content": content}]}
    start = time.monotonic()
    conn, response = fetch(ip, TEXT, "/v1/chat/completions", data, request_id=request_id)
    first, tokens, speed, answer, done = None, None, None, "", False
    try:
        if request_id:
            require(response.getheader("X-LocalAI-Request") == request_id, "Wrong chat request")
        for line in response:
            if line.strip() == b"data: [DONE]":
                done = True
                break
            if not line.startswith(b"data: {"):
                continue
            event = json.loads(line[6:])
            for choice in event.get("choices", []):
                value = choice["delta"].get("content") or ""
                if value:
                    first = first or time.monotonic()
                    answer += value
            if event.get("usage"):
                tokens = event["usage"]["completion_tokens"]
            if event.get("timings"):
                speed = event["timings"].get("predicted_per_second")
    finally:
        conn.close()
    end = time.monotonic()
    require(done and first and tokens, "Incomplete streamed completion or missing token count")
    targets = ("red", "circle") if vision else ("tokyo",)
    require(all(word in answer.lower() for word in targets), "Synthetic answer missed an expected term")
    timing = {"firstTokenS": round(first-start, 3), "totalS": round(end-start, 3), "tokens": tokens,
              "decodeTokensPerS": speed, "endToEndTokensPerS": round(tokens/(end-start), 3)}
    return timing, (start, end), answer.encode()


def upload(ip):
    boundary = secrets.token_hex(12)
    name = "check-" + secrets.token_hex(8) + ".png"
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
            'Content-Type: image/png\r\n\r\n').encode() + control() + f"\r\n--{boundary}--\r\n".encode()
    item = read(ip, IMAGE, "/api/upload/image", body, content_type="multipart/form-data; boundary=" + boundary)
    require(item["name"] == name and not item.get("subfolder"), "Unexpected worker upload")
    return name


def image_graph(release, case):
    """Same source and prompt for raw editing and the WebUI flat-colour guide."""
    require(case in JOBS and IMAGE in JOBS[case], "Expected an image benchmark")
    folder = release / "docker/comfyui/workflows"
    edit = case in ("edit", "recolor")
    graph = read_json(folder / ("edit.json" if edit else "generate.json"))
    if case == "recolor":
        mask = read_json(folder / "recolor.json")
        require(not graph.keys() & mask.keys() and graph["5"]["inputs"]["pixels"] == ["11", 0],
                "Check the colour mask against the editing workflow")
        mask["12"]["inputs"]["color"] = 0xff0000
        mask["13"]["inputs"]["color"] = 0x0000ff
        for key in ("width", "height"):
            mask["13"]["inputs"][key] = graph["11"]["inputs"][key]
        graph.update(mask)
        graph["5"]["inputs"]["pixels"] = ["14", 0]
    graph["6"]["inputs"]["text"] = EDIT if edit else PICTURE
    graph["3"]["inputs"]["seed"] = 77
    return graph


def image_job(ip, release, case):
    graph = image_graph(release, case)
    start = time.monotonic()
    if case in ("edit", "recolor"):
        graph["10"]["inputs"]["image"] = upload(ip)
    task = read(ip, IMAGE, "/prompt", {"prompt": graph, "client_id": secrets.token_hex(16)})
    job = task["prompt_id"]
    require(re.fullmatch("[a-zA-Z0-9_-]+", job), "Invalid image job identity")
    while time.monotonic() - start < 2700:
        jobdata = read(ip, IMAGE, "/history/" + job, timeout=30).get(job)
        if jobdata:
            require(jobdata["status"]["completed"] and jobdata["status"]["status_str"] == "success",
                    "Image job failed. Do not replay an uncertain submission.")
            file = jobdata["outputs"]["9"]["images"][0]
            image = read(ip, IMAGE, "/view?" + urlencode(file))
            require(image.startswith(b"\x89PNG") and struct.unpack(">II", image[16:24]) == (512, 512),
                    "Invalid generated image")
            end = time.monotonic()
            timing = {"totalS": round(end-start, 3), "outputBytes": len(image),
                      "sha256": hashlib.sha256(image).hexdigest()}
            return timing, (start, end), image
        time.sleep(0.5)
    raise TimeoutError("Completion unknown. Inspect the same worker before submitting anything else.")


def sample(info):
    path = Path("/sys/fs/cgroup/system.slice") / ("docker-" + info["Id"] + ".scope")
    cpu = dict(line.split() for line in (path / "cpu.stat").read_text().splitlines())
    return int(cpu["usage_usec"]), int((path / "memory.current").read_text()) // 1048576


def write_samples(folder, case, index, outputs):
    """Keep only the synthetic results in the private lab, outside the timed request."""
    require(case in JOBS and set(outputs) == set(JOBS[case]) and type(index) is int and 0 <= index < 10,
            "Unexpected benchmark outputs")
    for role, data in outputs.items():
        suffix = "txt" if role == TEXT else "png"
        path = folder / f"{case}-{index+1:02}.{suffix}"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(data)


def overlap(intervals):
    """Time with both requests in flight, independent of telemetry sample intervals."""
    start = max(left for left, right in intervals)
    end = min(right for left, right in intervals)
    require(end > start, "Combined requests did not overlap")
    return round(end - start, 6)


def measure(project, case, phase):
    items = project.containers()
    ip = address(items["traefik"])
    roles = JOBS[case]
    for role in roles:
        idle(items[role], role)
    initial = {name: sample(items[name])[0] for name in roles}
    peaks = {name: {"ramMiB": 0} for name in roles}
    cards = {name: compute.setting(project.cfg, name)["device"] for name in roles}
    available = usage()["MemAvailable"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        start = time.monotonic()
        inflight = {}
        if TEXT in roles:
            inflight[TEXT] = pool.submit(text_job, ip, case == "vision")
        if IMAGE in roles:
            inflight[IMAGE] = pool.submit(image_job, ip, project.release, case)
        while True:
            available = min(available, usage()["MemAvailable"])
            inventory = compute.inventory() if any(cards.values()) else {}
            for role in roles:
                item = peaks[role]
                cpu, ram = sample(items[role])
                item["ramMiB"] = max(item["ramMiB"], ram)
                item["cpuSeconds"] = round((cpu-initial[role])/1e6, 3)
                if cards[role]:
                    device = inventory[cards[role]]
                    for key in ("usedMiB", "utilization", "temperature"):
                        if device[key] is not None:
                            item[key] = max(item.get(key, 0), device[key])
            if all(task.done() for task in inflight.values()):
                break
            time.sleep(0.5)
        results = {role: task.result() for role, task in inflight.items()}
    for role in roles:
        if cards[role]:
            memory = compute.process_memory(items[role], cards[role])
            require(memory > 0, "No GPU memory owned by the inference container")
            peaks[role]["processGPUAfterMiB"] = memory
    record = {"case": case, "phase": phase, "timing": {k: v[0] for k, v in results.items()},
              "sampled": peaks, "minAvailableMiB": available, "sampleWindowS": round(time.monotonic()-start, 3)}
    if case == "combined":
        record["requestOverlapS"] = overlap([v[1] for v in results.values()])
    return record, {k: v[2] for k, v in results.items()}


def run_benchmark(args):
    project = Project(args.mode).existing()
    target = lab.guard(project)
    require(len(set(args.cases)) == len(args.cases), "Choose each case only once")
    require(report(project, True)["healthy"], "Start with healthy providers")
    folder = None
    if args.save_samples:
        folder = Path(tempfile.mkdtemp(prefix="benchmark-", dir=project.state))
        print("Synthetic outputs:", folder, file=sys.stderr, flush=True)
    base = read_json(project.applied)
    fixed = {"text": TEXT_INPUT, "vision": VISION_INPUT, "image": PICTURE, "edit": EDIT,
             "control": hashlib.sha256(control()).hexdigest(), "workflows": base["workflows"],
             "textRevision": base["modelRevision"], "imageRevision": base["imageRevision"], "seed": 77}
    fingerprint = hashlib.sha256(json.dumps(fixed, sort_keys=True).encode()).hexdigest()
    for case in args.cases:
        for index in range(args.samples):
            start_times = {}
            cold = args.cold and index == 0
            if cold:
                for role in JOBS[case]:
                    idle(project.containers()[role], role)
                    start = time.monotonic()
                    with redirect_stdout(sys.stderr):
                        project.restart([role])
                    start_times[role] = round(time.monotonic() - start, 3)
            phase = "cold-process" if cold else ("initial" if index == 0 else "warm")
            record, outputs = measure(project, case, phase)
            if folder:
                write_samples(folder, case, index, outputs)
            print(json.dumps({"time": utc(), "inputs": fingerprint, "model": base["model"],
                              "lab": target, "installation": hashlib.sha256(project.cfg["id"].encode()).hexdigest(),
                              "selection": compute.selected(project.cfg), "release": base["release"],
                              "restartToReadyS": start_times, **record}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=PORTS, required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("--cold", action="store_true", help="Restart just the measured role(s) before the first trial")
    parser.add_argument("--save-samples", action="store_true",
                        help="Keep synthetic answers and images for inspection in a new root-only lab folder")
    parser.add_argument("--samples", type=int, default=2, choices=range(1, 11))
    parser.add_argument("--cases", nargs="+", choices=JOBS, default=list(JOBS))
    options = parser.parse_args()
    with locked(options.mode):
        run_benchmark(options)
