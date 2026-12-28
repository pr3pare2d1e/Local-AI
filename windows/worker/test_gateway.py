"""Run on the locked ComfyUI image. Uses loopback, temporary keys and synthetic jobs only."""
import asyncio
import copy
import hashlib
from io import BytesIO
import json
import os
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
sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "docker/gpu"))
import gateway as worker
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

    return issue("gateway"), issue("consumer-comfyui"), issue("consumer-llama-cpp")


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
                    "contract": "b" * 64, "device": "GPU-" + str(uuid4())}
        data = BytesIO()
        Image.new("RGB", (512, 512), "red").save(data, "PNG")
        cls.data = data.getvalue()

    def proof(self):
        worker.EVIDENCE.write_text(json.dumps({"run": self.run_id, "device": self.spec["device"],
            "name": "test", "cudaMs": self.calls * 1.5, "convolutions": self.calls * 100}))

    async def asyncSetUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        worker.WORK = Path(root.name)
        for name in ("input", "output"):
            (worker.WORK / name).mkdir()
        for name in ("DRAIN", "LIVE", "EVIDENCE", "ASSIGNED"):
            setattr(worker, name, worker.WORK / name)
        self.client_id = str(uuid4())
        self.run_id = uuid4().hex
        self.calls = 0
        self.socket = None
        self.proof()
        self.headers = {"X-LocalAI-Run": self.run_id, "X-LocalAI-Request": self.client_id}
        provider = web.Application()
        provider.router.add_route("*", "/{path:.*}", self.fake)
        upstream = TestServer(provider)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        os.environ.update(LOCALAI_START_MS="1", LOCALAI_DRIVER="test")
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
        # Simulate a dropped upstream reply after ComfyUI actually accepted.
        self.service.requests[self.client_id]["state"] = "unknown"
        result = await self.fetch("/localai/request/" + self.client_id)
        self.assertEqual(result["state"], "submitted")
        self.assertEqual(result["prompt_id"], self.client_id)
        self.assertEqual(result["workflow"], "generate")
        self.assertEqual(self.calls, 1)
        await self.fetch("/localai/cancel/" + self.client_id, 400, "POST")
        await self.fetch("/view?filename=localai_00001_.png")
        await self.fetch("/localai/saved/" + self.client_id, method="POST")
        self.assertEqual(self.service.pending(), 0)

    async def test_edit(self):
        result = await self.fetch("/localai/assigned", method="POST")
        self.assertEqual(result["state"], "assigned")
        self.assertTrue(worker.ASSIGNED.exists())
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
        await self.fetch("/localai/assigned", 409, "POST")
        await self.fetch("/prompt", 409, "POST", headers={**self.headers, "X-LocalAI-Request": str(uuid4())},
                         json=request)


if __name__ == "__main__":
    unittest.main()
