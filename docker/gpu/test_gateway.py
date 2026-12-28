"""Run on the locked ComfyUI image. Uses loopback, temporary keys and synthetic jobs only."""
import asyncio
import copy
import hashlib
from io import BytesIO
import json
import struct
import time
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from aiohttp import ClientError, FormData, web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import images as worker
import text as chat
from gateway import configuration, validate_binding
from policy import allow_prompt, read_workflows


def certificates(path):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=path, check=True, stderr=subprocess.DEVNULL)

    openssl("req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048",
            "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=LocalAITest", "-days", "1")

    def issue(cn):
        openssl("req", "-new", "-nodes", "-newkey", "rsa:2048", "-subj", "/CN=" + cn,
                "-keyout", cn + ".key", "-out", "request")
        (path / "extensions").write_text("subjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\n")
        openssl("x509", "-req", "-in", "request", "-CA", "ca.pem", "-CAkey", "ca.key",
                "-CAcreateserial", "-days", "1", "-extfile", "extensions", "-out", cn + ".crt")
        purpose = ssl.Purpose.CLIENT_AUTH if cn == "gateway" else ssl.Purpose.SERVER_AUTH
        ctx = ssl.create_default_context(purpose, cafile=path / "ca.pem")
        ctx.load_cert_chain(path / (cn + ".crt"), path / (cn + ".key"))
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx

    return issue("gateway"), issue("localai-ubuntu"), issue("wrong-client")


class PrivateImages(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.server, cls.right, cls.wrong = certificates(Path(cls.temp.name))
        directory = Path(__file__).resolve().parents[2] / "docker/comfyui/workflows"
        hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in directory.glob("*.json")}
        cls.templates = read_workflows(directory, hashes)
        cls.spec = {"installation": "a" * 24, "mode": "deploy", "version": 1,
                    "contract": "b" * 64, "device": "GPU-" + str(uuid4()), "role": "comfyui"}
        data = BytesIO()
        Image.new("RGB", (512, 512), "red").save(data, "PNG")
        cls.data = data.getvalue()

    def proof(self):
        worker.EVIDENCE.write_text(json.dumps({"run": self.run_id, "device": self.spec["device"],
            "name": "test", "driver": "sample", "started": 0, "contract": self.spec["contract"],
            "cudaMs": self.calls * 1.5, "convolutions": self.calls * 100}))

    async def asyncSetUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        worker.WORK = Path(root.name)
        for name in ("input", "output"):
            (worker.WORK / name).mkdir()
        worker.EVIDENCE = worker.WORK / "EVIDENCE"
        self.client_id = str(uuid4())
        self.run_id = uuid4().hex
        self.calls = 0
        self.socket = None
        self.proof()
        self.headers = {"X-LocalAI-Run": self.run_id, "X-LocalAI-Request": self.client_id,
                        "X-LocalAI-Contract": self.spec["contract"]}
        provider = web.Application()
        provider.router.add_route("*", "/{path:.*}", self.fake)
        upstream = TestServer(provider)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        worker.TARGET = str(upstream.make_url("/")).rstrip("/")
        self.service = worker.Gateway(self.spec, self.run_id, self.templates)
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.service.handle)
        app.cleanup_ctx.append(self.service.clients)
        server = TestServer(app)
        await server.start_server(ssl=self.server)
        self.client = TestClient(server)
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def fake(self, request):
        path = request.path
        if path == "/api/system_stats":
            return web.json_response({"system": {"comfyui_version": "0.50.0", "pytorch_version": "2.10.0+cu128"},
                                      "devices": [{"type": "cuda", "vram_total": 2**32, "vram_free": 2**31}]})
        if path == "/api/object_info/CheckpointLoaderSimple":
            return web.json_response({"CheckpointLoaderSimple": {"input": {"required": {
                "ckpt_name": [["sd_turbo.safetensors"]]}}}})
        if path == "/prompt" and request.method == "GET":
            return web.json_response({"exec_info": {"queue_remaining": 0}})
        if path == "/ws":
            self.socket = web.WebSocketResponse()
            await self.socket.prepare(request)
            await self.socket.receive()
            return self.socket
        if path == "/api/upload/image":
            field = (await request.post())["image"]
            (worker.WORK / "input" / field.filename).write_bytes(field.file.read())
            return web.json_response({"name": field.filename, "type": "input", "subfolder": ""})
        if path == "/prompt":
            ident = (await request.json())["prompt_id"]
            self.calls += 1
            self.proof()
            (worker.WORK / "output/localai_00001_.png").write_bytes(self.data)
            if self.socket is not None:
                await self.socket.send_json({"type": "executing", "data": {
                    "prompt_id": ident, "node": None, "private": "synthetic-marker"}})
            return web.json_response({"prompt_id": ident})
        if path == "/history":
            return web.json_response({})
        if path.startswith("/history/"):
            return web.json_response({path.split("/")[-1]: {"private": "synthetic-marker",
                "status": {"completed": True, "status_str": "success"},
                "outputs": {"9": {"images": [{"type": "output", "subfolder": "",
                                                "filename": "localai_00001_.png"}]}}}})
        if path == "/view":
            return web.Response(body=self.data, content_type="image/png")
        raise web.HTTPNotFound()

    async def fetch(self, path, code=200, method="GET", headers=None, **kwargs):
        async with self.client.request(method, path, ssl=self.right,
                                       headers=headers if headers is not None else self.headers, **kwargs) as resp:
            body = await resp.read()
            self.assertEqual(resp.status, code, path)
            self.assertNotIn(b"synthetic-marker", body)
            return json.loads(body) if resp.content_type == "application/json" else body

    def graph(self, kind):
        base = copy.deepcopy(self.templates["generate" if kind == "generate" else "edit"])
        base["6"]["inputs"]["text"] = "synthetic-marker"
        if kind != "generate":
            base["10"]["inputs"]["image"] = self.client_id + ".png"
        if kind in ("recolor", "darken"):
            base.update(copy.deepcopy(self.templates[kind]))
            base["5"]["inputs"]["pixels"] = ["14" if kind == "recolor" else "34", 0]
            if kind == "darken":
                base["3"]["inputs"]["denoise"] = 0.5
        return {"prompt": base, "client_id": self.client_id}

    async def upload(self):
        form = FormData()
        form.add_field("image", self.data, filename=self.client_id + ".png", content_type="image/png")
        return await self.fetch("/api/upload/image", method="POST", data=form)

    async def test_boundary(self):
        no_key = ssl.create_default_context(cafile=Path(self.temp.name) / "ca.pem")
        with self.assertRaises((ClientError, OSError)):
            await self.client.get("/localai/health", ssl=no_key)
        async with self.client.get("/localai/health", ssl=self.wrong) as response:
            self.assertEqual(response.status, 400)
        check = await self.fetch("/localai/health", headers={})
        self.assertEqual((check["ready"], check["jobs"], check["role"]), (True, 0, "comfyui"))
        self.assertIsNone(check["lastProof"])
        await self.fetch("/prompt", 400, "POST", headers={**self.headers, "X-LocalAI-Contract": "z" * 64},
                         json=self.graph("generate"))
        for path in ("/history", "/queue", "/interrupt", "/api/system_stats", "/localai/restart"):
            await self.fetch(path, 404)
        await self.fetch("/localai/assigned", 400, "POST", headers={"X-LocalAI-Run": "0" * 32})
        await self.fetch("/prompt", 400, "POST", data='{"prompt":1,"prompt":2}')
        self.assertEqual(self.calls, 0)

    async def test_workflows(self):
        for kind in ("generate", "edit", "recolor", "darken"):
            name = None if kind == "generate" else self.client_id + ".png"
            payload = self.graph(kind)
            self.assertEqual(allow_prompt(payload, self.client_id, name, self.templates)[0], kind)
            for key, field, value in (("4", "ckpt_name", "changed"), ("3", "cfg", True),
                                      ("9", "filename_prefix", "../other"), ("3", "steps", 300)):
                changed = copy.deepcopy(payload)
                changed["prompt"][key]["inputs"][field] = value
                with self.assertRaises(ValueError):
                    allow_prompt(changed, self.client_id, name, self.templates)

    async def test_cancel(self):
        await self.upload()
        await self.fetch("/localai/drain", 409, "POST")
        for _ in range(2):
            status = await self.fetch("/localai/cancel/" + self.client_id, method="POST")
            self.assertEqual(status["state"], "rejected")
        self.assertEqual(self.calls, 0)
        self.assertFalse(list((worker.WORK / "input").iterdir()))

    async def test_delayed_request(self):
        missing = await self.fetch("/localai/request/" + self.client_id)
        self.assertEqual(missing["state"], "absent")
        receipt = await self.fetch("/localai/cancel/" + self.client_id, method="POST")
        self.assertEqual(receipt["state"], "rejected")
        await self.fetch("/prompt", 400, "POST", json=self.graph("generate"))
        self.assertEqual(self.calls, 0)

    async def test_generation_and_lost_receipt(self):
        request = self.graph("generate")
        await self.fetch("/prompt", method="POST", json=request)
        check = await self.fetch("/localai/health")
        self.assertEqual(check["activeProof"]["request"], self.client_id)
        self.assertEqual(check["activeProof"]["operations"], 100)
        self.assertIsNone(check["lastProof"])
        # Simulate a dropped upstream reply after ComfyUI actually accepted.
        self.service.requests[self.client_id]["state"] = "unknown"
        result = await self.fetch("/localai/request/" + self.client_id)
        self.assertEqual(result["state"], "submitted")
        self.assertEqual(result["prompt_id"], self.client_id)
        self.assertEqual(result["workflow"], "generate")
        self.assertEqual(self.calls, 1)
        self.assertIsNone((await self.fetch("/localai/health"))["activeProof"])
        await self.fetch("/localai/cancel/" + self.client_id, 400, "POST")
        await self.fetch("/view?filename=localai_00001_.png")
        await self.fetch("/localai/saved/" + self.client_id, method="POST")
        self.assertEqual(self.service.pending(), 0)

    async def test_edit(self):
        result = await self.fetch("/localai/assigned", method="POST")
        self.assertEqual(result["state"], "assigned")
        self.assertFalse(self.service.draining)
        await self.upload()
        request = self.graph("edit")
        async with self.client.ws_connect("/ws?clientId=" + self.client_id, ssl=self.right,
                                          headers=self.headers) as socket:
            job = await self.fetch("/prompt", method="POST", json=request)
            event = await asyncio.wait_for(socket.receive_json(), 3)
            self.assertEqual(event["data"], {"prompt_id": job["prompt_id"], "node": None})
        await self.fetch("/prompt", 400, "POST", json=request)
        await self.fetch("/localai/drain", 409, "POST")
        self.assertEqual(self.calls, 1)
        await self.fetch("/history/" + job["prompt_id"])
        await self.fetch("/view?filename=other.png", 400)
        self.assertEqual(await self.fetch("/view?filename=localai_00001_.png"), self.data)
        state = await self.fetch("/localai/request/" + self.client_id)
        self.assertEqual(state["inputSha256"], state["outputSha256"])
        self.assertEqual((state["cudaConvolutions"], state["ordinal"]), (100, 1))
        for _ in range(2):
            result = await self.fetch("/localai/saved/" + self.client_id, method="POST")
            self.assertEqual(result["state"], "saved")
        for directory in ("input", "output"):
            self.assertFalse(list((worker.WORK / directory).iterdir()))
        for _ in range(2):
            result = await self.fetch("/localai/drain", method="POST")
            self.assertEqual(result["state"], "draining")
        self.assertFalse((await self.fetch("/localai/health"))["ready"])
        await self.fetch("/prompt", 409, "POST", headers={**self.headers, "X-LocalAI-Request": str(uuid4())},
                         json=request)
        await self.fetch("/localai/assigned", method="POST")
        check = await self.fetch("/localai/health")
        self.assertTrue(check["ready"])
        self.assertEqual(check["lastProof"]["request"], self.client_id)
        self.assertEqual(check["lastProof"]["kind"], "edit")
        self.run_id = uuid4().hex
        self.proof()
        current = await self.fetch("/localai/health")
        self.assertNotEqual(current["run"], check["run"])
        self.assertIsNone(current["lastProof"])
        await self.fetch("/localai/drain", 400, "POST")


class PrivateText(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.server, cls.right, cls.wrong = certificates(Path(cls.temp.name))
        cls.spec = {"installation": "a" * 24, "mode": "deploy", "version": 1, "role": "llama-cpp",
                    "contract": "c" * 64, "device": "GPU-" + str(uuid4()), "cacheDigest": "e" * 64}

    def sample(self):
        content = (self.engine + "\n" + self.spec["cacheDigest"] + "\n" + str(time.time()) + "\n"
                   + self.spec["device"] + ", 600.0, GPU, 8192\n")
        (chat.EVIDENCE / "identity").write_text(content)
        (chat.EVIDENCE / "launches").write_bytes(struct.pack("<32sQ", self.engine.encode(), self.launches))

    async def asyncSetUp(self):
        chat.EVIDENCE = Path(self.temp.name)
        self.engine, self.run_id = uuid4().hex, uuid4().hex
        self.launches = 0
        self.no_gpu = self.busy = False
        self.submitted, self.finish = asyncio.Event(), asyncio.Event()
        self.finish.set()
        self.sample()
        self.headers = {"X-LocalAI-Contract": self.spec["contract"]}
        provider = web.Application()
        provider.router.add_route("*", "/{path:.*}", self.fake)
        upstream = TestServer(provider)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        chat.TARGET = str(upstream.make_url("/")).rstrip("/")
        self.service = chat.Gateway(self.spec, self.run_id)
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.service.handle)
        app.cleanup_ctx.append(self.service.clients)
        server = TestServer(app)
        await server.start_server(ssl=self.server)
        self.client = TestClient(server)
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def fake(self, request):
        if request.path == "/v1/models":
            return web.json_response({"data": [{"id": chat.ALIAS}]})
        if request.path == "/slots":
            return web.json_response([{"is_processing": self.busy, "private": "do not expose"}])
        if request.path in {"/v1/chat/completions", "/v1/completions"}:
            body = await request.json()
            if not self.no_gpu:
                self.launches += 10
                self.sample()
            self.submitted.set()
            await self.finish.wait()
            if body.get("stream"):
                return web.Response(body=b"data: mock\n\ndata: [DONE]\n\n", content_type="text/event-stream")
            return web.json_response({"choices": []})
        raise web.HTTPNotFound()

    async def fetch(self, path, code=200, method="GET", headers=None, **kwargs):
        async with self.client.request(method, path, ssl=self.right,
                                       headers=headers if headers is not None else self.headers, **kwargs) as resp:
            result = await resp.read()
            self.assertEqual(resp.status, code, (path, result))
            self.assertNotIn(b"do not expose", result)
            return json.loads(result) if resp.content_type == "application/json" else result

    async def test_stream_chat_vision_restart(self):
        initial = await self.fetch("/localai/health", headers={})
        self.assertTrue(initial["ready"])
        self.assertIsNone(initial["lastProof"])
        request = str(uuid4())
        headers = {**self.headers, "X-LocalAI-Request": request}
        chat_path = "/v1/chat/completions"
        payload = {"messages": [{"role": "user", "content": "Hi"}], "stream": True}
        output = await self.fetch(chat_path, method="POST", headers=headers, json=payload)
        self.assertIn(b"[DONE]", output)
        proof = (await self.fetch("/localai/health"))["lastProof"]
        self.assertEqual((proof["request"], proof["operations"], proof["kind"]), (request, 10, "chat"))
        await self.fetch(chat_path, 409, "POST", headers=headers, json=payload)
        img = {"type": "image_url", "image_url": {"url": "https://remote.invalid/image"}}
        payload = {"messages": [{"role": "user", "content": [img]}]}
        await self.fetch(chat_path, 400, "POST", json=payload)
        img["image_url"]["url"] = "data:image/png;base64,YQ=="
        await self.fetch(chat_path, method="POST", json=payload)
        self.assertEqual((await self.fetch("/localai/health"))["lastProof"]["kind"], "vision")
        self.engine = uuid4().hex
        self.sample()
        changed = await self.fetch("/localai/health")
        self.assertNotEqual(initial["run"], changed["run"])
        self.assertIsNone(changed["lastProof"])
        await self.fetch("/localai/drain", 400, "POST", headers={**headers, "X-LocalAI-Run": initial["run"]})

    async def test_reject_unproven_or_untrusted(self):
        self.no_gpu = True
        await self.fetch("/v1/completions", 502, "POST", json={"prompt": "Hi"})
        self.assertIsNone((await self.fetch("/localai/health"))["lastProof"])
        await self.fetch("/v1/models", 400, headers={})
        await self.fetch("/admin", 404)
        await self.fetch("/slots")
        await self.fetch("/localai/drain", 400, "POST")
        async with self.client.get("/localai/health", ssl=self.wrong) as resp:
            self.assertEqual(resp.status, 400)

    async def test_active_proof(self):
        ident = str(uuid4())
        self.finish.clear()
        task = asyncio.create_task(self.fetch("/v1/completions", method="POST", json={"prompt": "Check"},
                                             headers={**self.headers, "X-LocalAI-Request": ident}))
        try:
            await asyncio.wait_for(self.submitted.wait(), 3)
            for delta in (10, 12):
                self.launches = delta
                self.sample()
                status = await self.fetch("/localai/health")
                current = status["activeProof"]
                self.assertEqual((current["operations"], current["request"], current["run"]),
                                 (delta, ident, status["run"]))
                self.assertLessEqual(current["atMs"], status["sampleMs"])
                self.assertIsNone(status["lastProof"])
        finally:
            self.finish.set()
            await task
        result = await self.fetch("/localai/health")
        self.assertIsNone(result["activeProof"])
        self.assertEqual(result["lastProof"]["operations"], 12)

    async def test_drain_reactivation(self):
        headers = {**self.headers, "X-LocalAI-Run": self.run_id}
        self.busy = True
        await self.fetch("/localai/drain", 409, "POST", headers=headers)
        self.busy = False
        await self.fetch("/localai/drain", method="POST", headers=headers)
        self.assertFalse((await self.fetch("/localai/health"))["ready"])
        await self.fetch("/v1/completions", 409, "POST", json={"prompt": "Hi"})
        await self.fetch("/localai/assigned", method="POST", headers=headers)
        self.assertTrue((await self.fetch("/localai/health"))["ready"])

    def test_model_configuration(self):
        validate_binding("192.168.56.1")
        for invalid in ("0.0.0.0", "127.0.0.1", "10.0.2.2", "::", "8.8.8.8"):
            with self.assertRaises(ValueError):
                validate_binding(invalid)
        root = Path(self.temp.name)
        files = {}
        for name in ("mmproj-F16.gguf", "Qwen-test.gguf"):
            (root / name).write_bytes(b"test")
            files[name] = [4, hashlib.sha256(b"test").hexdigest()]
        (root / "worker.json").write_text(json.dumps({**self.spec, "files": files}))
        (root / "manifest.json").write_text(json.dumps({"files": files}))
        self.assertEqual(configuration("llama-cpp", root, root)["files"], files)
        with self.assertRaises(ValueError):
            configuration("comfyui", root, root)
        (root / "mmproj-F16.gguf").write_bytes(b"oops")
        with self.assertRaises(ValueError):
            configuration("llama-cpp", root, root)


if __name__ == "__main__":
    unittest.main()
