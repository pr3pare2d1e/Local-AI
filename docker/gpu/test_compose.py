"""Resolve both workers, storage and setup profiles without a running daemon or real credentials."""
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import unittest

DOCKER = Path(__file__).resolve().parents[1]


class PortableWorkers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Override the Windows sample paths on Linux. No files or directories are created.
        env = {**os.environ, "GPU_BIND_IP": "192.168.56.1", "TEXT_PORT": "8443", "IMAGE_PORT": "8444",
               "GPU_SECRETS": str(DOCKER / "gpu/absent"), "MODEL_SEED_DIR": str(DOCKER / "gpu/absent-seed")}
        cls.compose = json.loads(subprocess.check_output([
            "docker", "compose", "--env-file", "gpu/example.conf", "-f", "compose.gpu.yml",
            "--profile", "setup", "--profile", "seed", "config", "--format", "json"
        ], cwd=DOCKER, env=env))
        cls.services = cls.compose["services"]

    def test_boundary(self):
        published = {key for key, row in self.services.items() if row.get("ports")}
        self.assertEqual(published, {"images-gateway", "text-gateway"})
        for key, service in self.services.items():
            self.assertTrue(service["read_only"])
            self.assertFalse(service.get("privileged"))
            self.assertNotIn("docker.sock", json.dumps(service))
            self.assertIn("ALL", service["cap_drop"])
            devices = service.get("deploy", {}).get("resources", {}).get("reservations", {}).get("devices")
            self.assertEqual(bool(devices), key in {"llama-cpp", "comfyui"})
            if devices:
                self.assertEqual(devices[0]["driver"], "nvidia")
                self.assertIn("gpu", devices[0]["capabilities"])
            if key in published:
                port, = service["ports"]
                self.assertEqual((port["host_ip"], port["target"]), ("192.168.56.1", 8443))
                self.assertEqual(service["environment"]["GPU_BIND_IP"], port["host_ip"])
                self.assertEqual(str(port["published"]), "8443" if key == "text-gateway" else "8444")

    def test_independent_routes_and_caches(self):
        for role, engine in (("text", "llama-cpp"), ("images", "comfyui")):
            loader, api, raw = (self.services[key] for key in ("load-" + role, role + "-gateway", engine))
            self.assertEqual(raw["depends_on"]["load-" + role]["condition"], "service_completed_successfully")
            self.assertEqual(api["depends_on"][engine]["condition"], "service_healthy")
            self.assertEqual(api["command"], [engine])
            private = "private-" + role
            self.assertEqual(set(raw["networks"]), {private})
            self.assertTrue(self.compose["networks"][private]["internal"])
            self.assertEqual(set(api["networks"]), {private, role + "-ingress"})
            self.assertTrue(self.compose["networks"]["model-store"]["internal"])
            self.assertEqual(set(loader["networks"]), {"model-store"})
            self.assertFalse(loader.get("depends_on"))
            for service in (raw, api):
                self.assertEqual(service["logging"]["driver"], "none")
                self.assertEqual(service["user"], "10001:10001")
                mounts = {v["target"]: v for v in service["volumes"]}
                self.assertTrue(mounts["/models"]["read_only"])
                self.assertTrue(mounts["/models"]["volume"]["nocopy"])
                self.assertEqual(mounts["/models"]["source"], role + "-cache")
                self.assertEqual(mounts["/run/evidence"]["source"], role + "-evidence")
                self.assertEqual(mounts["/run/evidence"].get("read_only", False), service is api)
        for key in ("inputs", "outputs", "text-evidence", "images-evidence"):
            opts = self.compose["volumes"][key]["driver_opts"]
            self.assertEqual(opts["type"], "tmpfs")
            self.assertIn("size=", opts["o"])

    def test_cuda_models_allow_host_masks(self):
        # Both recolor and darken use GrowMask, which requires a NumPy-compatible tensor.
        tree = ast.parse((DOCKER / "gpu/observe_images.py").read_text())
        argv, = [ast.literal_eval(node.value) for node in ast.walk(tree)
                 if isinstance(node, ast.Assign) and any(
                     isinstance(target, ast.Attribute) and target.attr == "argv"
                     for target in node.targets)]
        self.assertIn("--highvram", argv)
        self.assertNotIn("--gpu-only", argv)
        self.assertNotIn("--cpu", argv)

    def test_native_cuda_pins_match(self):
        build = (DOCKER / "gpu/Dockerfile").read_text()
        overlay = (DOCKER / "docker-compose.cuda-text.yml").read_text()
        text = re.search(r"ghcr.io/ggml-org/llama.cpp@sha256:[a-f0-9]{64}", overlay).group()
        self.assertIn("FROM " + text + " AS text", build)
        source = (DOCKER / "comfyui/Dockerfile").read_text()
        self.assertIn(next(line for line in source.splitlines() if line.startswith("ADD --checksum")), build)
        self.assertIn("comfyui/torch.cuda.lock", build)
        self.assertIn("comfyui/requirements.lock", build)


if __name__ == "__main__":
    unittest.main()
