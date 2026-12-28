"""Resolve the four device combinations in each Compose mode. Does not run an inference process."""
import json
from itertools import product
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import compute
import workers
from core import ROOT, SERVICES, dotenv, run
from project import Project


def render(mode, text, images, directory):
    cfg = {"id": "a" * 24, "mode": mode, "project": "localai-" + mode, "source": "/opt/localai",
           "services": list(SERVICES), "ip": "127.0.0.1", "port": 18081, "browser": 18081,
           "model": "alternative", "compute": {}}
    for n, (role, gpu) in enumerate(zip(compute.ROLES, (text, images)), 1):
        uid = f"GPU-12345678-1234-1234-1234-{n:012x}" if gpu else None
        cfg["compute"][role] = compute.choice("cuda" if gpu else "cpu", uid)
    project = Project(mode)
    project.adopt(cfg)
    project.release = ROOT
    project.env_file = directory / "compose.env"
    project.env_file.write_text(dotenv(project.env))
    project.load_definition()
    spec = project.definition
    assert set(spec) == set(SERVICES)
    assert [n for n, v in spec.items() if v.get("ports")] == ["traefik"]
    assert compute.text_arguments(spec["llama-cpp"]["command"], text)
    assert ("-cuda:" in spec["comfyui"]["image"]) == images
    assert spec["comfyui"]["build"].get("args", {}).get("PROCESSOR", "cpu") == ("cuda" if images else "cpu")
    assert spec["llama-cpp"]["command"].count("local-assistant") == 1
    assert "/models/" + project.env["PROJECTOR_FILE"] in spec["llama-cpp"]["command"]
    assert "8192" in spec["llama-cpp"]["command"]
    for role in compute.ROLES:
        item = cfg["compute"][role]
        if item["device"]:
            assert spec[role]["restart"] == "no"
        item["location"] = "worker"
        definition = workers.definition(project, role, spec[role])
        result = json.loads(run("docker", "compose", "-f", "-", "config", "--format", "json",
                                stdin=json.dumps(definition)))
        assert set(result["services"]) == {role, "ingress"}
        assert result["networks"]["private"]["internal"]
        assert result["networks"]["transit"]["external"]
        gateway = result["services"]["ingress"]
        provider = result["services"][role]
        compute.check_definition(cfg, role, provider)
        assert "build" not in provider and set(provider["networks"]) == {"private"} and provider["read_only"]
        assert provider["labels"]["io.localai.contract"] == workers.contract(project, role)
        assert all(not v.get("ports") and v["logging"]["driver"] == "none" for v in (gateway, provider))
        assert all(m["read_only"] for v in (gateway, provider) for m in v["volumes"])
        assert not any(word in json.dumps(result) for word in ("docker.sock", "/run/operations", "client.key",
                                                               "webui.db", "/app/backend/data", "operator.hash"))
        if role == "comfyui":
            assert len(provider["tmpfs"]) == 5
            assert all("uid=10001" in t and "size=128m" in t for t in provider["tmpfs"])
    print("Resolved", mode, *[item["processor"] for item in cfg["compute"].values()], "and both private workers")
    if not text and not images:
        cfg["ip"] = "10.0.2.15"
        cfg["compute"] = {"comfyui": compute.choice(
            "cuda", "GPU-12345678-1234-1234-1234-000000000001", "external")}
        project.adopt(cfg)
        project.env_file.write_text(dotenv(project.env))
        project.load_definition()
        assert not compute.overlays(cfg) and "IMAGE_GPU" not in project.env
        assert not project.definition["comfyui"].get("ports")
        assert "-cuda:" not in project.definition["comfyui"]["image"]
        assert any(v["target"] == "/run/localai-jobs" and v["type"] == "bind"
                   for v in project.definition["open-webui"]["volumes"])
        print("Resolved", mode, "Windows images with independent CPU service definition")
        cfg["ip"] = "127.0.0.1"
        for a, b in product((False, True), repeat=2):
            cfg["compute"] = {
                role: compute.choice("cuda", "GPU-12345678-1234-1234-1234-000000000001", "remote")
                if gpu else compute.choice() for role, gpu in zip(compute.ROLES, (a, b))}
            project.adopt(cfg)
            project.env_file.write_text(dotenv(project.env))
            project.load_definition()
            assert not compute.overlays(cfg)
            assert "IMAGE_GPU" not in project.env and "TEXT_GPU" not in project.env
            for role in compute.ROLES:
                assert not project.definition[role].get("ports")
        print("Resolved", mode, "all four CPU and private GPU selections")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for case in product(("dev", "deploy"), (False, True), (False, True)):
            render(*case, Path(tmp))
