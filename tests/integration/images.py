"""Check only the shape and hashes of a synthetic ComfyUI job through internal Traefik."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import PORTS, run
import compute
import workers
from probes import address
from project import Project


def history(mode, action, expect, source, colors, darken=False, prompt_id=None):
    app = Project(mode).existing()
    lab.guard(app)
    assert not compute.external(app.cfg), "Use the paired request receipt for Windows images"
    if prompt_id:
        assert re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", prompt_id)
    ip = address(app.containers()["traefik"])
    assert ip
    conn = HTTPConnection(ip, 8081, timeout=30)
    endpoint = "/api/history/" + prompt_id if prompt_id else "/api/history"
    conn.request("GET", endpoint, headers={"Host": "images.ai.test"})
    with conn.getresponse() as response:
        assert response.status == 200
        rows = json.load(response)
    print("Matching image jobs:", len(rows))
    if action == "count":
        return
    assert rows
    if prompt_id:
        assert set(rows) == {prompt_id}, "The expected image job was not found"
    elif len(rows) > 1:
        assert expect, "Specify --prompt-id or a unique --output-sha"
        matches = []
        for key, item in rows.items():
            for image in item.get("outputs", {}).get("9", {}).get("images", []):
                filename = image["filename"]
                if (image.get("type") != "output" or image.get("subfolder") != ""
                        or not re.fullmatch(r"localai_[0-9]+_\.png", filename)):
                    continue
                probe = HTTPConnection(ip, 8081, timeout=30)
                try:
                    probe.request("GET", "/view?type=output&filename=" + filename, headers={"Host": "images.ai.test"})
                    with probe.getresponse() as response:
                        if response.status == 200 and hashlib.sha256(response.read(16777217)).hexdigest() == expect:
                            matches.append(key)
                finally:
                    probe.close()
        assert len(matches) == 1, "Specify --prompt-id for an ambiguous or missing result"
        prompt_id, = matches
    job = rows[prompt_id] if prompt_id else next(iter(rows.values()))
    assert job["status"]["completed"], "Image job incomplete"
    assert job["status"]["status_str"] == "success", "Image job failed"
    graph = job["prompt"][2]
    types = sorted(node["class_type"] for node in graph.values())
    path = app.release / "docker/comfyui/workflows" / (action + ".json")
    template = json.loads(path.read_text())
    if darken:
        assert action == "edit" and not colors
        mask = json.loads((path.parent / "darken.json").read_text())
        for key, value in mask.items():
            assert graph[key] == value, "Warm colour guide not applied as specified"
        assert graph["5"]["inputs"]["pixels"] == ["34", 0]
        assert graph["3"]["inputs"]["denoise"] == 0.5
        template.update(mask)
    if colors:
        assert action == "edit"
        mask = json.loads((path.parent / "recolor.json").read_text())
        for n, rgb in zip(("12", "13"), colors, strict=True):
            assert re.fullmatch(r"[0-9a-fA-F]{6}", rgb)
            mask[n]["inputs"]["color"] = int(rgb, 16)
        for key, value in mask.items():
            assert graph[key] == value, "Color guide not applied as specified"
        assert graph["5"]["inputs"]["pixels"] == ["14", 0]
        template.update(mask)
    expected_nodes = sorted(node["class_type"] for node in template.values())
    assert types == expected_nodes, "Incorrect workflow"
    assert graph["4"]["inputs"]["ckpt_name"] == "sd_turbo.safetensors"
    assert graph["6"]["inputs"]["text"].strip()
    print("Job completed with expected", action, "graph and checkpoint")

    def verify(folder, filename, digest):
        assert re.fullmatch(r"[a-zA-Z0-9_ .-]+", filename) and filename not in (".", "..")
        if workers.separate(app.cfg, "comfyui"):
            cid = app.containers()["comfyui"]["Id"]
            actual = run("docker", "exec", cid, "sha256sum", "--", f"/work/{folder}/{filename}").split()[0]
        else:
            parent = (app.state / "comfy" / folder).resolve(strict=True)
            file = (parent / filename).resolve(strict=True)
            assert file.parent == parent and file.is_file()
            with file.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
        print(folder, "SHA256", actual[:12])
        if digest:
            assert actual == digest, "Unexpected " + folder + " checksum"

    result = job["outputs"]["9"]["images"][0]
    assert result["type"] == "output" and result["subfolder"] == ""
    verify("output", result["filename"], expect)
    if action == "edit":
        assert source, "Supply --source-sha to verify the real input"
        verify("input", graph["10"]["inputs"]["image"], source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["count", "generate", "edit"])
    parser.add_argument("--mode", choices=PORTS, default="deploy")
    parser.add_argument("--output-sha")
    parser.add_argument("--prompt-id")
    parser.add_argument("--source-sha")
    parser.add_argument("--colors", nargs=2, metavar=("FROM_RGB", "TO_RGB"))
    parser.add_argument("--darken", action="store_true")
    args = parser.parse_args()
    history(args.mode, args.action, args.output_sha, args.source_sha, args.colors, args.darken, args.prompt_id)
