"""Offline tests of installation policy and rendering. No Docker or root required."""

from asyncio import run
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import assets
import compute
import core
import legacy_vbox
import project
import stack

sys.path.insert(0, str(core.ROOT / "docker/open-webui"))
from localai_tools import for_turn
import localai_edits as edits

# unittest discovers the imported cases alongside this file's local tests.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tool_policy import ToolPolicy as ToolPolicy


class SavedImages(unittest.IsolatedAsyncioTestCase):
    a, b, c, d = [f"00000000-0000-0000-0000-{i:012d}" for i in range(1, 5)]

    def assistant(self, ident):
        return {
            "role": "assistant",
            "files": [{"type": "image", "id": ident, "url": f"/api/v1/files/{ident}/content"}],
        }

    def turn(self, text, files=None):
        return {"id": "current", "role": "user", "content": text, "files": files}

    async def lookup(self, ident, owner):
        if owner == "owner":
            return {
                self.a: edits.Source(self.a, self.a, "Golden dog named Barnaby"),
                self.b: edits.Source(self.b, self.a, "Black dog named Barnaby"),
                self.c: edits.Source(self.c, self.c, "Sailboat"),
            }.get(ident)

    def test_intent(self):
        for text in (
            "Make his coat black",
            "Give him a blue collar",
            "Edit the first picture",
            "Make the dog black and give him a short adoption pitch",
            "Can you make the dog black in the image and below give him a killer description?",
            "You did not edit the image, please edit the image by changing the dog black and adding description below",
        ):
            self.assertTrue(edits.intent(text, True), text)
        for text in (
            "What colour is his coat?",
            "Don't edit the picture",
            "Make the description shorter",
            "How would you make it black?",
            "Write an adoption pitch for this photo",
            "Please make a new image of a dog",
            "Create a new image of a bird",
            "Edit the caption for the black dog",
            "Remember that I like the black dog",
            "Search online for black dog pictures",
            "Describe this image",
        ):
            self.assertIsNone(edits.intent(text, True), text)
        self.assertIsNone(edits.intent("Give him a blue collar", False))
        offered = {"generate_image": {"spec": {}, "callable": AsyncMock()}}
        for text in ("What colour is his coat?", "Make the description shorter.", "Do not edit the photo."):
            self.assertNotIn("generate_image", for_turn(offered, text))
        self.assertIn("generate_image", for_turn(offered, "Draw a new picture of a dog."))
        self.assertNotIn("generate_image", for_turn({}, "Edit the last image."))

    async def test_active_branch_and_original(self):
        a, b, c = map(self.assistant, (self.a, self.b, self.c))
        history = [a, b, self.turn("Describe him."), {"role": "assistant", "content": "A dog."}]
        for text, expected in (
            ("Give him a blue collar", self.b),
            ("Give the original a green collar", self.a),
            ("Edit the first picture", self.a),
            ("Edit the second image", self.b),
        ):
            edit = edits.prepare(history + [self.turn(text)], "current")
            await edit.select("owner", self.lookup)
            self.assertEqual(edit.source.id, expected)
        edit = edits.prepare([a, b, c, self.turn("Edit the original dog image")], "current")
        await edit.select("owner", self.lookup)
        self.assertEqual(edit.source.id, self.a)
        edit = edits.prepare([a, c, self.turn("Edit the original image")], "current")
        await edit.select("owner", self.lookup)
        self.assertEqual(edit.error, edits.ASK)
        self.assertIsNone(edits.prepare([a, self.turn("Edit the image")], "different"))
        # Hidden branches and other chats are never consulted to resolve roots.
        edit = edits.prepare([b, self.turn("Edit the original picture")], "current")
        await edit.select("owner", self.lookup)
        self.assertEqual(edit.error, edits.MISSING)
        edit = edits.prepare([a, self.turn("Edit the image", c["files"])], "current")
        await edit.select("owner", self.lookup)
        self.assertEqual(edit.source.id, self.c)
        # The chat UI stores uploaded PNGs as files with the bare UUID in
        # both fields. A malformed current upload must never fall back to a.
        upload = {"type": "file", "id": self.c, "url": self.c, "content_type": "image/png"}
        for url, owner, expected in (
            (self.c, "owner", self.c),
            (self.a, "owner", None),
            (self.c, "other", None),
            ("https://example.invalid", "owner", None),
        ):
            edit = edits.prepare([a, self.turn("Edit the image", [{**upload, "url": url}])], "current")
            await edit.select(owner, self.lookup)
            self.assertEqual(edit.source.id if edit.source else None, expected)
            self.assertEqual(edit.error, None if expected else edits.MISSING)

    async def test_missing_denied_and_ambiguous_never_generate(self):
        a, b = self.assistant(self.a), self.assistant(self.b)
        gone = self.assistant(self.d)
        mixed = {"role": "assistant", "files": a["files"] + b["files"]}
        remote = self.assistant(self.a)
        remote["files"][0]["url"] = "https://example.invalid/x"
        receipt = self.assistant(self.a)
        receipt["output"] = [
            {"type": "function_call", "name": edits.IMAGE, "call_id": "one"},
            {
                "type": "function_call_output",
                "call_id": "one",
                "output": [{"text": json.dumps({"status": "success", "images": b["files"]})}],
            },
        ]
        end = self.turn("Edit the picture")
        for messages, owner, expected in (
            ([end], "owner", edits.MISSING),
            ([a, gone, end], "owner", edits.MISSING),
            ([a, end], "other", edits.MISSING),
            ([mixed, end], "owner", edits.ASK),
            ([remote, end], "owner", edits.MISSING),
            ([receipt, end], "owner", edits.MISSING),
            ([a, self.turn("Edit the image", mixed["files"])], "owner", edits.ASK),
        ):
            edit = edits.prepare(messages, "current")
            await edit.select(owner, self.lookup)
            self.assertEqual(edit.error, expected)
            job = AsyncMock()
            self.assertIn("error", await edit.execute(None, job, None, None))
            job.assert_not_awaited()
        edit = edits.prepare([a, end], "current")
        await edit.bind("owner", {"chat_id": "foo", "message_id": "bar"}, False)
        self.assertEqual(edit.error, edits.DISABLED)

    async def test_edit_one_shot_and_verified_result(self):
        import localai_tools
        import asyncio

        source = self.assistant(self.a)
        edit = edits.prepare(
            [source, self.turn("Make the dog black and give him a short adoption pitch")], "current"
        )
        await edit.select("owner", self.lookup)
        data = "data:image/png;base64,AQ=="

        async def native(**kw):
            self.assertEqual(kw["image_urls"], [data])
            self.assertNotIn("adoption", kw["prompt"])
            self.assertNotIn("golden", kw["prompt"].lower())
            self.assertIn("black", kw["prompt"])
            self.assertEqual(localai_tools.image_metadata({})["localai_edit"]["original"], self.a)
            folder = core.ROOT / "docker/comfyui/workflows"
            workflow = json.loads((folder / "edit.json").read_text())
            localai_tools.guide_edit(workflow, folder)
            self.assertEqual(workflow["5"]["inputs"]["pixels"], ["34", 0])
            self.assertEqual(workflow["34"]["inputs"]["mask"], ["30", 0])
            self.assertEqual(workflow["3"]["inputs"]["denoise"], 0.5)
            return json.dumps({"status": "success", "images": [{"id": self.b}]})

        fn = AsyncMock(side_effect=native)
        load = AsyncMock(return_value=data)
        saved = AsyncMock(return_value=True)
        # Pillow belongs to the WebUI container. The synthetic one-byte input
        # tests dispatch and provenance, not the separate pixel mask.
        with patch.object(localai_tools, "requested_fill", return_value=None):
            results = await asyncio.gather(
                *(edit.execute(fn, localai_tools.image_job, load, saved) for _ in range(2))
            )
        self.assertTrue(edit.done)
        self.assertEqual(sum("success" in result for result in results), 1)
        self.assertEqual(fn.await_count, 1)
        saved.assert_awaited_once_with(self.b)
        self.assertIsNone(localai_tools.image_metadata(None))
        self.assertIsNone(edits.coat_colour("give him a black bow tie", "a golden retriever"))
        self.assertIsNone(edits.coat_colour("make the background black", "a golden retriever"))

    async def test_caption_with_intro(self):
        edit = edits.Edit("make the circle blue", "write a caption", [], [], set(), done=True)
        intro = "Here is a one-sentence caption for your edited picture: "
        model = AsyncMock(return_value={"choices": [{"message": {"content": intro + '"A blue circle."'}}]})
        self.assertEqual(await edit.reply(None, None, "test", model), "A blue circle.")
        edit.done = False
        edit.error = edits.FAILED
        for claim in (
            "I edited the picture.",
            "![image](/api/v1/files/1/content)",
            "https://example.invalid",
        ):
            model.return_value = {"choices": [{"message": {"content": intro + claim}}]}
            result = await edit.reply(None, None, "test", model)
            self.assertIn("unavailable", result)
            self.assertNotIn(claim, result)

    async def test_failure_copy_and_unknown_result(self):
        for response, error in (
            ('{"error":"private path"}', edits.FAILED),
            ('{"error":"timed out"}', edits.UNKNOWN),
            ('{"status":"success","images":[]}', edits.UNKNOWN),
            (json.dumps({"status": "success", "images": [{"id": self.b}]}), edits.UNKNOWN),
        ):
            edit = edits.prepare(
                [self.assistant(self.a), self.turn("Make him black and write a short caption")], "current"
            )
            await edit.select("owner", self.lookup)
            result = await edit.execute(
                None,
                AsyncMock(return_value=response),
                AsyncMock(return_value="data:image/png;base64,AQ=="),
                AsyncMock(return_value=False),
            )
            self.assertEqual(json.loads(result), {"error": error})
            model = AsyncMock(return_value={"choices": [{"message": {"content": "Meet Barnaby!"}}]})
            self.assertEqual(
                await edit.reply(None, None, "test", model), error + "\n\n**Draft**\n\nMeet Barnaby!"
            )
            self.assertNotIn("tools", model.await_args.args[1])
            model.side_effect = RuntimeError()
            self.assertIn("unavailable", await edit.reply(None, None, "test", model))
            edit.copy = ""
            self.assertEqual(await edit.reply(None, None, "test", model), error)


class Policy(unittest.TestCase):
    def test_source_change_refused_before_publish(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            first = [("sample.sh", b"first\n", 0o755)]
            with patch.object(core.source, "entries", return_value=first):
                revision = core.snapshot(core.ROOT, dest)
            saved = (dest / "SOURCE.sha256").read_bytes()
            changed = [("sample.sh", b"changed\n", 0o755)]
            with patch.object(core.source, "entries", return_value=changed):
                self.assertRaisesRegex(
                    core.Problem, "Working copy changed", core.snapshot, core.ROOT, dest, revision
                )
            self.assertEqual((dest / "SOURCE.sha256").read_bytes(), saved)
            self.assertEqual((dest / "sample.sh").read_bytes(), b"first\n")

    def test_migration_guard(self):
        import sqlite3

        with sqlite3.connect(":memory:") as db:
            db.execute("create table alembic_version(version_num text)")
            self.assertRaises(core.Problem, project.verify_schema, db)
            db.execute("insert into alembic_version values (?)", (project.WEBUI_SCHEMA,))
            project.verify_schema(db)
            db.execute("update alembic_version set version_num='interrupted'")
            self.assertRaises(core.Problem, project.verify_schema, db)

    def test_image_inputs_are_bound_to_current_upload(self):
        native = AsyncMock(return_value="ok")
        tools = {"generate_image": {"callable": native, "spec": {}}}
        picture = "data:image/png;base64,AQ=="
        upload = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": picture}}]}
        call = for_turn(tools, "Edit", [upload])["generate_image"]["callable"]
        run(call(prompt="blue", image_urls=["/tmp/ignored"], size="5000x5000"))
        native.assert_awaited_once_with(prompt="blue", image_urls=[picture], size="512x512")
        self.assertIn("error", run(call(prompt="duplicate")))
        self.assertEqual(native.await_count, 1)
        call = for_turn(tools, "New", [upload, {"role": "user", "content": "new"}])["generate_image"][
            "callable"
        ]
        run(call(prompt="forest"))
        native.assert_awaited_with(prompt="forest", image_urls=None, size="512x512")
        upload["content"][0]["image_url"]["url"] = "https://example.invalid/image"
        call = for_turn(tools, "Edit", [upload])["generate_image"]["callable"]
        self.assertIn("error", run(call(prompt="edit")))
        self.assertEqual(native.await_count, 2)

    def test_flat_illustration_mask(self):
        import localai_tools

        bg, fg = (224, 201, 34), (38, 173, 123)
        palette = [(30, fg), (70, bg)]
        self.assertEqual(localai_tools.flat_fill(palette, [bg] * 4, 100), fg)
        self.assertIsNone(localai_tools.flat_fill(palette, [bg, bg, fg, bg], 100))
        self.assertIsNone(localai_tools.flat_fill(palette, [bg] * 4, 130))
        self.assertIsNone(localai_tools.flat_fill([(30, (*fg, 0)), (70, bg)], [bg] * 4, 100))
        self.assertIsNone(localai_tools.requested_fill("Make the background orange.", ""))
        self.assertIsNone(localai_tools.requested_fill("Do not paint the star green.", ""))
        self.assertIsNone(localai_tools.requested_fill("Describe this sign.", ""))
        folder = core.ROOT / "docker/comfyui/workflows"
        raw = (folder / "edit.json").read_text()
        workflow = json.loads(raw)
        localai_tools.guide_edit(workflow, folder)
        self.assertEqual(workflow, json.loads(raw))
        token = localai_tools._colors.set((0x26AD7B, 0xF07D35))
        try:
            localai_tools.guide_edit(workflow, folder)
            self.assertEqual(workflow["12"]["inputs"]["color"], 0x26AD7B)
            self.assertEqual(workflow["13"]["inputs"]["color"], 0xF07D35)
            self.assertEqual(workflow["14"]["inputs"]["mask"], ["15", 0])
            self.assertEqual(workflow["15"]["inputs"]["mask"], ["12", 0])
            self.assertEqual(workflow["15"]["class_type"], "GrowMask")
            self.assertEqual(workflow["5"]["inputs"]["pixels"], ["14", 0])
            self.assertRaises(RuntimeError, localai_tools.guide_edit, workflow, folder)
        finally:
            localai_tools._colors.reset(token)

    def test_image_result_keeps_references_and_errors(self):
        success = {"status": "success", "images": ["/content/example"], "message": "Continue."}
        failure = '{"error":"Image service unavailable"}'
        native = AsyncMock(side_effect=[json.dumps(success), failure])
        tools = {"generate_image": {"callable": native, "spec": {}}}

        def new_call():
            return for_turn(tools, "Generate")["generate_image"]["callable"]

        response = json.loads(run(new_call()(prompt="A flower")))
        self.assertEqual(response["images"], success["images"])
        self.assertIn("caption", response["message"])
        self.assertEqual(run(new_call()(prompt="A landscape")), failure)

    def test_model_policy(self):
        defaults = json.loads((core.ROOT / "docker/open-webui/defaults.json").read_text())
        for key in (
            "ENABLE_SIGNUP",
            "ENABLE_OAUTH_SIGNUP",
            "ENABLE_DIRECT_CONNECTIONS",
            "ENABLE_OLLAMA_API",
            "ENABLE_LOCAL_WEB_FETCH",
            "AIOHTTP_CLIENT_ALLOW_REDIRECTS",
            "ENABLE_MEMORY_BACKGROUND_REVIEW",
            "ENABLE_AUTOMATIONS",
        ):
            self.assertIs(defaults[key], False)
        metadata = defaults["DEFAULT_MODEL_METADATA"]
        self.assertIs(metadata["capabilities"]["file_context"], True)
        for category in ("knowledge", "chats", "notes", "files"):
            self.assertIs(metadata["builtinTools"][category], False)
        self.assertIs(defaults["ENABLE_WEB_SEARCH_CONFIRMATION"], True)
        self.assertEqual(defaults["DEFAULT_MODEL_PARAMS"]["function_calling"], "native")
        self.assertEqual(defaults["EMBEDDING_MODEL"], "/models/embedding")
        self.assertIn("{{CONTEXT}}", defaults["RETRIEVAL_PROMPT_TEMPLATE"])

    def test_offline_catalog_keeps_the_only_supported_alias(self):
        defaults = json.loads((core.ROOT / "docker/open-webui/defaults.json").read_text())
        self.assertIs(defaults["ENABLE_PERSISTENT_CONFIG"], False)
        self.assertEqual(defaults["OPENAI_API_BASE_URLS"], "http://text.ai.test:8081/v1")
        self.assertEqual(defaults["DEFAULT_MODELS"], "local-assistant")
        self.assertEqual(
            defaults["OPENAI_API_CONFIGS"],
            {
                "0": {"enable": True, "connection_type": "local", "model_ids": ["local-assistant"]},
            },
        )

    def test_invalid_cli_ports(self):
        for option in ("--guest-port", "--browser-port"):
            for value in ("0", "-1", "65536"):
                _, args = stack.arguments(["install", option, value])
                with self.assertRaisesRegex(core.Problem, "Invalid (guest|browser) port"):
                    project.Project("deploy").prepare_new(args)

    def test_native_install_and_restore_default_to_loopback_cpu(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(project, "BASE", Path(tmp)), \
                patch.object(project, "run", return_value=""), patch.object(project, "check_port"), \
                patch.object(core.shutil, "which", return_value="/usr/bin/tool"), \
                patch.object(core.shutil, "disk_usage") as disk, patch.object(core, "run") as probe, \
                patch.object(legacy_vbox, "check_host", side_effect=AssertionError("Legacy network probe")):
            disk.return_value.free = 80 * 1024**3
            for mode, port in core.PORTS.items():
                _, args = stack.arguments(["install", "--mode", mode])
                app = project.Project(mode)
                app.prepare_new(args)
                self.assertEqual((app.cfg["ip"], app.cfg["port"], app.cfg["browser"]),
                                 ("127.0.0.1", port, port))
                self.assertEqual(app.env["CHAT_ORIGIN"], f"http://ai.localhost:{port}")
                self.assertEqual(app.env["PLATFORM_ORIGIN"], f"http://platform.localhost:{port}")
                self.assertTrue(all(item == compute.choice() for item in compute.selected(app.cfg).values()))
                self.assertFalse(any(key.endswith("_GPU") for key in app.env))
                self.assertFalse(app.state.exists())
            self.assertTrue(all(call.args[0] == "docker" for call in probe.call_args_list))

    def test_binding_rejects_unknown_addresses_and_port_remapping(self):
        cfg = dict(ip=core.LOOPBACK, port=18080, browser=18080)
        for change in ({"ip": address} for address in
                       ("", "::", "::1", "0.0.0.0", "localhost", "127.0.0.2", "192.168.1.7", "10.0.2.16", None)):
            with self.assertRaises(core.Problem), patch.object(core.socket, "socket", side_effect=AssertionError):
                core.check_port({**cfg, **change})
        for change in ({"browser": 80}, {"browser": 17480}, {"browser": True}, {"port": 80}):
            with self.assertRaises(core.Problem):
                core.validate_binding({**cfg, **change})
        with tempfile.TemporaryDirectory() as tmp:
            app = project.Project("dev")
            app.manifest = Path(tmp) / "installation.json"
            app.manifest.touch()
            app.cfg = cfg
            _, args = stack.arguments(["install", "--mode", "dev", "--virtualbox", "--yes"])
            with patch.object(app, "existing"), patch.object(stack, "check_host"), \
                    self.assertRaisesRegex(core.Problem, "separate installation"):
                stack.install(app, args)
            self.assertEqual(app.manifest.read_bytes(), b"")

    def test_legacy_binding_requires_matching_guest_and_nat(self):
        cfg = dict(mode="deploy", project="localai-deploy", id="a"*24, source="/opt/test",
                   ip="10.0.2.15", port=18080, browser=80, services=list(core.SERVICES))
        core.validate(cfg, "deploy")
        self.assertEqual(core.environment(cfg)["CHAT_ORIGIN"], "http://ai.localhost")
        self.assertEqual(core.environment(cfg)["TEXT_FILE"], "Qwen3.5-0.8B-Q4_K_M.gguf")
        gateway = [{"gateway": "10.0.2.2", "dev": "eth7"}]
        iface = {"ifname": "eth7", "flags": ["UP"],
                 "addr_info": [{"family": "inet", "local": "10.0.2.15", "prefixlen": 24}]}
        with patch.object(legacy_vbox, "PRODUCT") as product, patch.object(legacy_vbox, "run") as probe:
            product.read_text.return_value = "Virtual Machine"
            with self.assertRaises(core.Problem):
                legacy_vbox.check_host(cfg)
            probe.assert_not_called()
            product.read_text.return_value = "VirtualBox"
            probe.side_effect = [json.dumps(gateway), json.dumps([iface])]
            legacy_vbox.check_host(cfg)
            for route, nic in ((gateway * 2, iface), (gateway, {**iface, "master": "bridge"}),
                               (gateway, {**iface, "ifname": "eth8"}), (gateway, {**iface, "flags": []})):
                probe.side_effect = [json.dumps(route), json.dumps([nic])]
                with self.assertRaises(core.Problem):
                    legacy_vbox.check_host(cfg)

    def test_compose_cannot_widen_the_listener(self):
        app = project.Project("deploy")
        app.cfg = dict(ip=core.LOOPBACK, port=18080)
        published = dict(host_ip=core.LOOPBACK, target=8080, published="18080", protocol="tcp")
        for ports in ([], [published, published], [{**published, "host_ip": "0.0.0.0"}],
                      [{**published, "published": "80"}], [{**published, "target": 8188}],
                      [{**published, "protocol": "udp"}]):
            services = {name: {} for name in core.SERVICES}
            services["traefik"]["ports"] = ports
            with patch.object(app, "compose", return_value=json.dumps({"services": services})), \
                    self.assertRaisesRegex(core.Problem, "Gateway port"):
                app.load_definition()

    def test_preview_matches_expanded_selection(self):
        from contextlib import redirect_stdout
        from io import StringIO

        app = project.Project("dev")
        app.cfg = {"ip": "127.0.0.1", "port": 18081}
        app.assets = {**core.ASSETS, "llama-cpp": "alternative"}
        app.enabled = ["traefik", "llama-cpp"]
        output = StringIO()
        with redirect_stdout(output):
            app.preview(True, ["open-webui"])
        self.assertIn("Enabled: traefik, llama-cpp, open-webui", output.getvalue())
        self.assertIn("Qwen3.5 2B", output.getvalue())
        self.assertNotIn("open-webui", output.getvalue().split("Unavailable:")[1])
        self.assertEqual(app.enabled, ["traefik", "llama-cpp"])
        self.assertRaises(core.Problem, app.preview, True, ["traefik"])

    def test_selection(self):
        self.assertEqual(core.selected(["llama-cpp"], "dev"), ["traefik", "llama-cpp"])
        for bad in [
            [],
            ["all", "backend"],
            ["backend", "backend"],
            ["open-webui"],
            ["frontend"],
            ["--help"],
            ["../status.sh"],
            ["$(true)"],
        ]:
            with self.assertRaises(core.Problem):
                core.selected(bad, "dev")
        self.assertRaises(core.Problem, core.selected, ["traefik"], "deploy")

    def test_environment(self):
        for value in ["test\nA=1", "$HOME", "a=b", "a#b", "a b", "\u0000"]:
            self.assertRaises(core.Problem, core.dotenv, {"VALUE": value})
        self.assertRaises(core.Problem, json.loads, '{"a":"b","a":"c"}', object_pairs_hook=core.pairs)

    def test_gateway(self):
        private = core.render_routes(core.SERVICES, False)["http"]["routers"]
        self.assertEqual(set(private), {"llama-cpp", "comfyui", "searxng"})
        for router in private.values():
            self.assertEqual(router["entryPoints"], ["provider"])
        public = core.render_routes(core.SERVICES, True)["http"]["routers"]
        self.assertNotIn("Path", public["open-webui"]["rule"])
        self.assertIn("platform.localhost", public["backend"]["rule"])
        self.assertEqual(public["backend"]["middlewares"], ["strip-api"])
        self.assertFalse(core.render_routes(["traefik"], True)["http"]["routers"])

    def test_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            asset = Path(folder) / "probe.txt"
            asset.write_bytes(b"test")
            self.assertRaisesRegex(ValueError, "Checksum mismatch", assets.verify, asset, 4, "0" * 64)

    def test_unavailable_assets_are_never_fetched_by_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model_dir = patch.object(assets, "model_path", return_value=root)
            with model_dir, patch.object(assets.subprocess, "run") as cmd:
                self.assertRaisesRegex(ValueError, "Missing", assets.prepare, "image", False)
                cmd.assert_not_called()
            other = root / "unexpected"
            other.write_bytes(b"test")
            link = root / "link"
            link.symlink_to(other)
            self.assertRaisesRegex(
                ValueError, "Missing or wrong size", assets.verify, link, 4, core.source.digest(b"test")
            )

    def test_bind_conflict(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.assertRaises(
                core.Problem, core.check_port,
                {"ip": "127.0.0.1", "port": sock.getsockname()[1], "browser": sock.getsockname()[1]}
            )

    def test_passwords(self):
        pw = "test only: not deployed"
        one = core.password_hash(pw)
        self.assertNotIn(pw, one)
        self.assertNotEqual(one, core.password_hash(pw))


if __name__ == "__main__":
    unittest.main()
