"""Guest-side checks. They complement, and cannot replace, the browser journey."""
import argparse
import base64
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import sys
import time

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from project import Project
from probes import address, probe
from core import run

parser = argparse.ArgumentParser()
parser.add_argument("--mode", choices=["dev", "deploy", "restore"], default="deploy")
parser.add_argument("--public-search", action="store_true")
parser.add_argument("--diagram", type=Path)
parser.add_argument("--text", action="store_true")
args = parser.parse_args()
app = Project(args.mode).existing()
lab.guard(app)
containers = app.containers()
gateway = address(containers["traefik"])
assert gateway
for service, info in containers.items():
    if service != "traefik":
        assert not info["HostConfig"]["PortBindings"]
    assert not any("docker.sock" in m["Source"] for m in info["Mounts"])
for hostname in ("text.ai.test", "images.ai.test", "search.ai.test", "unknown.invalid"):
    assert probe(app.cfg["ip"], app.cfg["port"], "/v1/models", hostname, 404)
print("No Docker socket mounts or published provider routes")


def get(host, path, data=None):
    conn = HTTPConnection(gateway, 8081, timeout=1800)
    headers = {"Host": host, "Content-Type": "application/json"}
    conn.request("POST" if data else "GET", path, json.dumps(data) if data else None, headers)
    resp = conn.getresponse()
    assert resp.status == 200, (host, path.split("?")[0], resp.status)
    return resp


if "llama-cpp" in containers:
    models = json.load(get("text.ai.test", "/v1/models"))
    assert [m["id"] for m in models["data"]] == ["local-assistant"]
    print("One private chat model")
if "comfyui" in containers:
    info = json.load(get("images.ai.test", "/api/system_stats"))
    print("Image service", info["devices"][0]["type"])
    nodes = json.load(get("images.ai.test", "/api/object_info"))
    for name in ("generate", "edit", "recolor", "darken"):
        workflow = json.loads((app.release / "docker/comfyui/workflows" / (name + ".json")).read_text())
        assert all(n["class_type"] in nodes for n in workflow.values())
    assert "sd_turbo.safetensors" in str(nodes["CheckpointLoaderSimple"])
    print("Generation and editing node types and checkpoint found")
    conn = HTTPConnection(gateway, 8081, timeout=20)
    key = base64.b64encode(secrets.token_bytes(16)).decode()
    conn.request("GET", "/ws", headers={"Host": "images.ai.test", "Connection": "Upgrade",
                 "Upgrade": "websocket", "Sec-WebSocket-Key": key, "Sec-WebSocket-Version": "13"})
    with conn.getresponse() as socket:
        assert socket.status == 101, ("ComfyUI /ws", socket.status)
        challenge = (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
        assert socket.getheader("Sec-WebSocket-Accept") == base64.b64encode(hashlib.sha1(challenge).digest()).decode()
    conn.close()
    print("Private image workflow WebSocket upgraded through Traefik")
if args.public_search:
    if "open-webui" in containers:
        print(run("docker", "exec", "-i", containers["open-webui"]["Id"], "python", "-",
                  timeout=80, stdin="""
import json, socket, urllib.request
with open('/opt/localai/defaults.json') as stream:
    config = json.load(stream)
assert config['WEB_SEARCH_ENGINE'] == 'searxng'
url = config['SEARXNG_QUERY_URL']
assert url == 'http://search.ai.test:8081/search'
assert socket.gethostbyname("search.ai.test") == socket.gethostbyname("traefik")
with urllib.request.urlopen(url + "?q=Ubuntu%20Server%20documentation&format=json", timeout=45) as reply:
    results = json.load(reply)
print('From WebUI via Traefik, public results', len(results['results']),
      'engine failures', len(results['unresponsive_engines']))
assert results['results']
"""))
    else:
        results = json.load(get("search.ai.test", "/search?q=Ubuntu%20Server%20documentation&format=json"))
        print("Public results", len(results["results"]), "engine failures", len(results["unresponsive_engines"]))
        assert results["results"]
if args.text:
    start = time.monotonic()
    body = {"model": "local-assistant", "temperature": 0, "max_tokens": 45, "stream": True,
            "messages": [{"role": "user", "content": "What is the capital of Japan? Just the city."}]}
    with get("text.ai.test", "/v1/chat/completions", body) as response:
        deltas = [json.loads(row[6:])["choices"][0]["delta"].get("content") or ""
                  for row in response if row.startswith(b"data: {")]
    assert "tokyo" in "".join(deltas).lower() and len(deltas) > 1
    print("Streamed capital-city answer", round(time.monotonic() - start, 1), "s")
    body.update(stream=False, max_tokens=100, messages=[{"role": "user",
                "content": "Call the get_current_timestamp tool now."}],
                tools=[{"type": "function", "function": {"name": "get_current_timestamp",
                        "description": "Get the current time", "parameters": {"type": "object", "properties": {}}}}])
    call = json.load(get("text.ai.test", "/v1/chat/completions", body))["choices"][0]["message"]
    assert call["tool_calls"][0]["function"]["name"] == "get_current_timestamp"
    print("Native function call")
if args.diagram:
    payload = base64.b64encode(args.diagram.read_bytes()).decode()
    body = {"model": "local-assistant", "temperature": 0, "max_tokens": 140,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + payload}},
                {"type": "text", "text": "Read the diagram. Which component routes requests and which software is under Search? Give both product names."}]}]}
    start = time.monotonic()
    answer = json.load(get("text.ai.test", "/v1/chat/completions", body))["choices"][0]["message"]["content"].lower()
    print("Vision", round(time.monotonic() - start, 1), "s. Router:", "traefik" in answer, "Search:", "searxng" in answer)
    assert "traefik" in answer and "searxng" in answer
