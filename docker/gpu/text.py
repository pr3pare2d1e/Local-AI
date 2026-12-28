"""Single-slot llama.cpp proxy. Only this gateway shares the engine's private network."""
import asyncio
import json
from pathlib import Path
import re
import struct
import time
from uuid import uuid4

from aiohttp import ClientError, ClientSession, ClientTimeout, web

from gateway import authorize, proof
from policy import check, pairs, request_id

TARGET = "http://llama-cpp:8080"
EVIDENCE = Path("/run/evidence")
LIMIT = 36 * 1024 * 1024
ALIAS = "local-assistant"


def modality(payload, path):
    check(payload.get("model", ALIAS) == ALIAS)
    check(type(payload.get("stream", False)) is bool)
    # Do not expose llama.cpp's server-side paths, adapters or URL fetchers.
    check(not {"lora", "adapters", "api_key", "image_data", "input_audio",
               "chat_template", "n_keep", "id_slot"}.intersection(payload))
    vision = False
    if path == "/v1/completions":
        check(isinstance(payload["prompt"], str))
        return "chat"
    check(isinstance(payload["messages"], list) and payload["messages"])
    for message in payload["messages"]:
        content = message.get("content")
        if content is None or isinstance(content, str):
            continue
        check(isinstance(content, list))
        for part in content:
            if part["type"] == "text":
                check(isinstance(part["text"], str))
            else:
                check(part["type"] == "image_url")
                url = part["image_url"]["url"]
                check(re.fullmatch(r"data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+=*", url))
                vision = True
    return "vision" if vision else "chat"


class Gateway:
    def __init__(self, spec, run):
        self.spec, self.run = spec, run
        self.draining = self.active = False
        self.engine = self.last_proof = None
        self.window = None
        self.seen = set()

    async def clients(self, app):
        async with ClientSession(base_url=TARGET, timeout=ClientTimeout(total=1800, sock_connect=3),
                                 trust_env=False) as self.session:
            yield

    def sample(self):
        run, cache, stamp, device = (EVIDENCE / "identity").read_text().splitlines()
        check(cache == self.spec["cacheDigest"])
        uuid, driver, name, total = device.split(", ")
        check(uuid == self.spec["device"])
        # The profiler publishes a new counter inode each time llama.cpp
        # initializes. Its first 32 bytes bind the sample to the engine run.
        token, count = struct.unpack("<32sQ", (EVIDENCE / "launches").read_bytes())
        check(run == token.decode("ascii") and re.fullmatch("[a-f0-9]{32}", run))
        if run != self.engine:
            if self.engine is not None:
                check(not self.active)
                self.run = uuid4().hex
                self.last_proof = None
                self.seen.clear()
            self.engine = run
            self.startup = max(0, time.time() - float(stamp))
            self.gpu = {"driver": driver, "name": name, "totalMiB": int(total),
                        "freeMiB": None, "usedMiB": None, "temperature": None, "utilization": None}
        return count

    async def get(self, path):
        async with self.session.get(path, timeout=4, allow_redirects=False) as response:
            check(response.status == 200)
            return await response.json()

    async def slots(self):
        slot, = await self.get("/slots")
        check(type(slot["is_processing"]) is bool)
        return [{"is_processing": self.active or slot["is_processing"]}]

    async def health(self):
        state = {k: self.spec[k] for k in ("version", "role", "installation", "mode", "device", "contract")}
        state.update(processor=None, ready=False, jobs=int(self.active), startupS=0,
                     issue="gpu_unavailable", lastProof=None, activeProof=None)
        try:
            count = self.sample()
            if self.window:
                client, kind, before = self.window
                if count > before:
                    state["activeProof"] = proof(self.run, client, kind, count - before)
            models, slots = await asyncio.gather(self.get("/v1/models"), self.slots())
            check(any(model["id"] == ALIAS for model in models["data"]))
            state.update(processor="cuda", ready=not self.draining, startupS=self.startup,
                         jobs=int(slots[0]["is_processing"] or self.active), lastProof=self.last_proof,
                         issue="not_ready" if self.draining else None, gpu=self.gpu)
        except (ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError, struct.error):
            pass
        state.update(run=self.run, sampleMs=time.time_ns() // 1_000_000, draining=self.draining)
        return web.json_response(state)

    async def infer(self, request):
        check(request.content_type == "application/json")
        ids = request.headers.getall("X-LocalAI-Request", [str(uuid4())])
        check(len(ids) == 1)
        client = request_id(ids[0])
        if self.active or self.draining or client in self.seen:
            raise web.HTTPConflict()
        if len(self.seen) >= 65536:
            raise web.HTTPServiceUnavailable()
        self.active = True
        try:
            payload = json.loads(await request.read(), object_pairs_hook=pairs)
            kind = modality(payload, request.path)
            # A cancelled downstream stream can leave the engine slot busy.
            # Never attribute the tail of that request to the next one.
            slot, = await self.get("/slots")
            if slot["is_processing"] is not False:
                raise web.HTTPConflict()
            before = self.sample()
            self.window = (client, kind, before)
            self.seen.add(client)
            async with self.session.post(request.path, json=payload, allow_redirects=False) as upstream:
                if upstream.status != 200:
                    raise web.HTTPBadGateway()
                content_type = "text/event-stream" if payload.get("stream") else "application/json"
                check(upstream.content_type == content_type)
                reply = web.StreamResponse(headers={"Content-Type": content_type, "Cache-Control": "no-store",
                                                    "X-LocalAI-Request": client, "X-LocalAI-Run": self.run})
                # Hold initial headers/keepalives until at least one successful
                # kernel or graph launch in this process and request window.
                prefix = bytearray()
                async for chunk in upstream.content.iter_chunked(16384):
                    if not reply.prepared:
                        prefix.extend(chunk)
                        if self.sample() <= before:
                            check(len(prefix) < 65536)
                            continue
                        await reply.prepare(request)
                        await reply.write(bytes(prefix))
                        prefix.clear()
                    else:
                        await reply.write(chunk)
                if not reply.prepared:
                    raise web.HTTPBadGateway()
                self.last_proof = proof(self.run, client, kind, self.sample() - before)
                await reply.write_eof()
                return reply
        finally:
            self.window = None
            self.active = False

    async def handle(self, request):
        try:
            path = request.path
            if path != "/localai/health":
                self.sample()
            authorize(request, self.spec, self.run)
            check(not request.query_string)
            if request.method == "GET":
                check(not request.can_read_body)
                if path == "/localai/health":
                    return await self.health()
                if path == "/slots":
                    return web.json_response(await self.slots())
                if path in {"/health", "/v1/models"}:
                    return web.json_response(await self.get(path))
            elif request.method == "POST":
                if path in {"/localai/assigned", "/localai/drain"}:
                    check(not request.can_read_body)
                    if (await self.slots())[0]["is_processing"] or self.active:
                        raise web.HTTPConflict()
                    self.draining = path.endswith("/drain")
                    return web.json_response({"run": self.run, "state": "draining" if self.draining else "assigned"})
                if path in {"/v1/chat/completions", "/v1/completions"}:
                    return await self.infer(request)
            raise web.HTTPNotFound()
        except web.HTTPException:
            raise
        except (ClientError, asyncio.TimeoutError, OSError, struct.error):
            return web.json_response({"error": "unavailable"}, status=503)
        except Exception:
            return web.json_response({"error": "denied"}, status=400)
