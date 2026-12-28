"""Authenticated image-only ingress. No management actions or Docker access."""
import asyncio
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData, WSMsgType, web
from PIL import Image

from gateway import authorize, proof as result_proof
from policy import allow_prompt, check, filename_for, pairs, request_id

TARGET = "http://comfyui:8188"
MIB = 1024 * 1024
LIMIT = 25 * MIB
EVIDENCE = Path("/run/evidence/observed.json")
WORK = Path("/work")
FINISHED = {"saved", "failed", "rejected"}


def observed():
    return json.loads(EVIDENCE.read_bytes())


def discard_input(row):
    if "filename" in row:
        (WORK / "input" / row["filename"]).unlink(missing_ok=True)
        del row["filename"]


class Gateway:
    def __init__(self, spec, run, templates):
        self.spec, self.run, self.templates = spec, run, templates
        self.requests = {}
        self.streams = set()
        self.submissions = 0
        self.last_proof = None
        self.draining = False
        self.engine = None
        self.issue = None

    def sample(self):
        value = observed()
        check(value["device"] == self.spec["device"] and value["contract"] == self.spec["contract"])
        if self.engine != value["run"]:
            # Reconnect only after the previous provider was idle. A pending
            # receipt remains pinned to the old process until reconciled.
            if self.engine is not None:
                check(not self.pending() and not self.streams)
                self.run = uuid4().hex
                self.last_proof = None
                self.issue = None
                self.requests.clear()
            self.engine = value["run"]
            self.startup = max(0, time.time() - value["started"])
        return value

    async def clients(self, app):
        async with ClientSession(base_url=TARGET, timeout=ClientTimeout(total=90, sock_connect=3),
                                 trust_env=False) as self.session:
            yield

    def pending(self):
        return sum(row["state"] not in FINISHED for row in self.requests.values())

    def reserve(self, client):
        if self.pending() or self.draining or self.issue:
            raise web.HTTPConflict()
        check(client not in self.requests)
        if len(self.requests) >= 4096:
            # Preserve duplicate detection for this run. A clean stop starts a fresh run.
            raise web.HTTPServiceUnavailable()
        row = {"state": "preparing", "prompt_id": None, "run": self.run, "request": client}
        self.requests[client] = row
        return row

    async def get(self, path):
        async with self.session.get(path, timeout=4, allow_redirects=False) as response:
            check(response.status == 200)
            return await response.json()

    async def health(self):
        result = {k: self.spec[k] for k in ("version", "installation", "mode", "device", "contract")}
        result.update(run=self.run, processor=None, role="comfyui", ready=False, jobs=self.pending(),
                      startupS=0, sampleMs=time.time_ns() // 1_000_000, issue="gpu_unavailable",
                      lastProof=None, activeProof=None, draining=self.draining)
        try:
            proof = self.sample()
            result.update(run=self.run, lastProof=self.last_proof, startupS=self.startup)
            for row in self.requests.values():
                if row["state"] in {"unknown", "submitted"} and "cudaConvolutions" not in row:
                    before = row["before"]
                    delta = proof["convolutions"] - before["convolutions"]
                    if proof["run"] == before["run"] and delta > 0 and proof["cudaMs"] > before["cudaMs"]:
                        result["activeProof"] = result_proof(self.run, row["request"], row["workflow"], delta)
                    break
            stats, queue, models = await asyncio.gather(
                self.get("/api/system_stats"), self.get("/prompt"),
                self.get("/api/object_info/CheckpointLoaderSimple"))
            result["jobs"] = max(queue["exec_info"]["queue_remaining"], self.pending())
            check(stats["system"]["comfyui_version"] == "0.50.0")
            check(stats["system"]["pytorch_version"] == "2.10.0+cu128")
            checkpoints = models["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
            check(checkpoints == ["sd_turbo.safetensors"])
            check(len(stats["devices"]) == 1)
            device = stats["devices"][0]
            check(device["type"] == "cuda")
            total, free = (device[k] // MIB for k in ("vram_total", "vram_free"))
            fault = "not_ready" if self.draining else self.issue
            result.update(processor="cuda", ready=fault is None, issue=fault,
                          gpu={"name": proof["name"], "driver": proof["driver"],
                               "totalMiB": total, "freeMiB": free, "usedMiB": total - free,
                               "utilization": None, "temperature": None})
            metrics = json.loads(EVIDENCE.with_name("metrics.json").read_bytes())
            if metrics["run"] == self.engine and 0 <= time.time() - metrics["time"] <= 12:
                result["gpu"].update(utilization=metrics.get("utilization"), temperature=metrics.get("temperature"))
        except (ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError, IndexError):
            pass
        result["sampleMs"] = time.time_ns() // 1_000_000
        return web.json_response(result)

    def assignment(self, path):
        # No await between deciding and recording. This only gates admissions.
        if self.pending() or self.streams:
            raise web.HTTPConflict()
        if path == "localai/assigned":
            if self.issue:
                raise web.HTTPConflict()
            self.draining = False
            state = "assigned"
        else:
            self.draining = True
            state = "draining"
        return web.json_response({"run": self.run, "state": state})

    async def upload(self, request, client):
        row = self.reserve(client)
        row["state"] = "uploading"
        try:
            check(request.content_type == "multipart/form-data")
            form = await request.post()
            check(set(form) <= {"image", "type", "overwrite", "subfolder"})
            check(len(form.getall("image")) == 1)
            field = form["image"]
            name = filename_for(client, field.filename)
            raw = field.file.read(LIMIT + 1)
            check(0 < len(raw) <= LIMIT)
            with Image.open(BytesIO(raw)) as image:
                check(image.format in ("PNG", "JPEG", "WEBP") and image.width * image.height <= 25_000_000)
                check(getattr(image, "n_frames", 1) == 1)
                image.verify()
            row["filename"] = name
            body = FormData()
            body.add_field("image", raw, filename=name, content_type="application/octet-stream")
            async with self.session.post("/api/upload/image", data=body, allow_redirects=False) as r:
                check(r.status == 200)
                saved = await r.json()
            check(saved["name"] == name and saved["type"] == "input" and not saved["subfolder"])
            row.update(state="uploaded", inputSha256=hashlib.sha256(raw).hexdigest())
            return web.json_response(saved)
        except Exception:
            row["state"] = "rejected"
            discard_input(row)
            raise

    async def submit(self, request, client):
        row = self.requests.get(client)
        if row is None:
            row = self.reserve(client)
        check(row["state"] in {"preparing", "uploaded"})
        row["state"] = "checking"
        try:
            check(request.content_type == "application/json")
            payload = json.loads(await request.read(), object_pairs_hook=pairs)
            kind, body = allow_prompt(payload, client, row.get("filename"), self.templates)
            proof = self.sample()
        except Exception:
            row["state"] = "rejected"
            discard_input(row)
            raise
        self.submissions += 1
        # ComfyUI v0.50 accepts a caller-provided UUID. Retain it even when
        # the upstream response is interrupted. Never replay the submission.
        body["prompt_id"] = client
        row.update(state="unknown", prompt_id=client, workflow=kind, before=proof, ordinal=self.submissions)
        async with self.session.post("/prompt", json=body, allow_redirects=False) as response:
            if response.status == 400:
                row["state"] = "rejected"
                discard_input(row)
            check(response.status == 200)
            prompt = request_id((await response.json())["prompt_id"])
            check(prompt == client)
        row.update(prompt_id=prompt, state="submitted")
        return web.json_response({"prompt_id": prompt, "node_errors": {}})

    async def history(self, row):
        prompt = row["prompt_id"]
        check(prompt and row["state"] in {"unknown", "submitted", "downloaded", "failed"})
        details = await self.get("/history/" + prompt)
        if prompt not in details:
            return {}
        item = details[prompt]
        if row["state"] == "unknown":
            row["state"] = "submitted"
        state = item["status"]
        if state["status_str"] == "error":
            if any(m[0] == "execution_error" and m[1].get("exception_type", "").endswith("OutOfMemoryError")
                   for m in state.get("messages", [])):
                self.issue = "out_of_memory"
            row["state"] = "failed"
            discard_input(row)
            return {prompt: {"outputs": {}, "status": {"completed": False, "status_str": "error"}}}
        check(state["completed"] and state["status_str"] == "success")
        image, = item["outputs"]["9"]["images"]
        check(image["type"] == "output" and image["subfolder"] == "")
        check(re.fullmatch(r"localai_[0-9]+_\.png", image["filename"]))
        after = self.sample()
        delta = after["cudaMs"] - row["before"]["cudaMs"]
        check(delta > 0 and after["run"] == row["before"]["run"]
              and after["convolutions"] > row["before"]["convolutions"])
        if "cudaConvolutions" not in row:
            self.last_proof = result_proof(self.run, prompt, row["workflow"],
                                           after["convolutions"] - row["before"]["convolutions"])
        row.update(output=image["filename"], cudaMs=delta,
                   cudaConvolutions=after["convolutions"] - row["before"]["convolutions"])
        return {prompt: {"outputs": {"9": {"images": [image]}},
                         "status": {"completed": True, "status_str": "success"}}}

    async def download(self, request, row):
        check(row["state"] in {"submitted", "downloaded"} and "output" in row)
        query = request.query
        check(set(query) <= {"filename", "subfolder", "type"} and not query.get("subfolder"))
        check(query["filename"] == row["output"] and query.get("type", "output") == "output")
        async with self.session.get("/view", params={"filename": row["output"], "type": "output"},
                                    allow_redirects=False) as response:
            check(response.status == 200 and response.content_type == "image/png")
            data = await response.read()
        check(data.startswith(b"\x89PNG\r\n\x1a\n"))
        row.update(state="downloaded", outputSha256=hashlib.sha256(data).hexdigest())
        return web.Response(body=data, content_type="image/png")

    async def events(self, source, socket, client):
        async for event in source:
            if event.type != WSMsgType.TEXT:
                continue
            item = event.json()
            data = item.get("data", {})
            if item["type"] not in ("executing", "progress", "execution_error", "execution_success"):
                continue
            if data.get("prompt_id") != client or client not in self.requests:
                continue
            safe = {k: data[k] for k in ("prompt_id", "node", "value", "max") if k in data}
            await socket.send_json({"type": item["type"], "data": safe})
            if item["type"] == "execution_error" or (item["type"] == "executing" and data["node"] is None):
                break

    async def stream(self, request, client):
        check(request.query.get("clientId") == client and client not in self.streams)
        check(not self.streams and not self.draining)
        self.streams.add(client)
        try:
            async with self.session.ws_connect("/ws", params={"clientId": client}, compress=0) as source:
                socket = web.WebSocketResponse(max_msg_size=1024, compress=False)
                await socket.prepare(request)
                tasks = [asyncio.create_task(self.events(source, socket, client)),
                         asyncio.create_task(socket.receive())]
                try:
                    # A disconnected client cannot strand the sole stream.
                    # No downstream messages can control the provider.
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await socket.close()
                return socket
        finally:
            self.streams.discard(client)

    def status(self, row):
        fields = ("request", "run", "state", "prompt_id", "workflow", "cudaMs", "cudaConvolutions", "ordinal",
                  "inputSha256", "outputSha256")
        return web.json_response({k: row[k] for k in fields if k in row})

    async def finalize(self, row, operation):
        if operation == "saved":
            check(row["state"] in {"downloaded", "saved"})
            row["state"] = "saved"
        else:
            check(row["state"] in {"uploaded", "rejected"})
            row["state"] = "rejected"
        discard_input(row)
        if "output" in row:
            # ComfyUI may reuse a filename once it no longer exists. A replay
            # of an earlier saved receipt must never delete a newer result.
            (WORK / "output" / row.pop("output")).unlink(missing_ok=True)
            async with self.session.post("/history", json={"delete": [row["prompt_id"]]},
                                         allow_redirects=False) as r:
                check(r.status == 200)
        return self.status(row)

    async def route(self, request):
        path = request.path.removeprefix("/api/") if request.path.startswith("/api/") else request.path[1:]
        verb = request.method
        if (verb, path) == ("GET", "localai/health"):
            return await self.health()
        if verb == "POST" and path in ("localai/assigned", "localai/drain"):
            return self.assignment(path)
        check(len(request.headers.getall("X-LocalAI-Request", [])) == 1)
        client = request_id(request.headers["X-LocalAI-Request"])
        if (verb, path) == ("POST", "upload/image"):
            return await self.upload(request, client)
        if (verb, path) == ("POST", "prompt"):
            return await self.submit(request, client)
        if (verb, path) == ("GET", "ws"):
            return await asyncio.wait_for(self.stream(request, client), 1800)
        row = self.requests.get(client)
        if row is None:
            if verb == "GET" and path == "localai/request/" + client:
                return self.status({"state": "absent", "prompt_id": None, "run": self.run, "request": client})
            if verb == "POST" and path == "localai/cancel/" + client:
                # Record a negative acknowledgement before confirming it to
                # the VM. A delayed upload or submission then cannot arrive.
                if len(self.requests) >= 4096:
                    raise web.HTTPServiceUnavailable()
                row = {"state": "rejected", "prompt_id": None, "run": self.run, "request": client}
                self.requests[client] = row
                return self.status(row)
            raise web.HTTPNotFound()
        if verb == "GET" and path == "history/" + str(row.get("prompt_id")):
            return web.json_response(await self.history(row))
        if verb == "GET" and path == "view":
            return await self.download(request, row)
        if verb == "GET" and path == "localai/request/" + client:
            if row["state"] in {"submitted", "unknown"}:
                await self.history(row)
            return self.status(row)
        for action in ("saved", "cancel"):
            if verb == "POST" and path == "localai/" + action + "/" + client:
                return await self.finalize(row, action)
        raise web.HTTPNotFound()

    async def handle(self, request):
        try:
            if request.path != "/localai/health":
                self.sample()
            authorize(request, self.spec, self.run)
            if request.method == "POST" and request.path.endswith("/prompt"):
                check(0 < (request.content_length or 0) <= 128 * 1024)
            elif request.method == "POST" and request.path.endswith("/upload/image"):
                check(0 < (request.content_length or 0) <= LIMIT + MIB)
            else:
                check(not request.can_read_body)
            return await self.route(request)
        except web.HTTPException:
            raise
        except (ClientError, asyncio.TimeoutError, OSError):
            return web.json_response({"error": "unavailable"}, status=503)
        except Exception:
            return web.json_response({"error": "denied"}, status=400)
