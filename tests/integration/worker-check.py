"""Private GPU/CPU worker acceptance. Never contact a public endpoint or retry a submission."""
import argparse
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
from pathlib import Path
import secrets
import socket
import ssl
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "scripts/lib"), str(HERE)]
from benchmark import PICTURE, read
import compute
from core import Problem, locked, read_json, require, run, wait_for
from probes import ROUTES, address, report, routes_ok
from processor import idle, no_connections
import lab
from project import Project
import workers


def tls(app, role, endpoint, path, identity=None):
    client = app.state / "routes/clients"
    ctx = ssl.create_default_context(cafile=str(client / role / "ca.crt"))
    if identity:
        ctx.load_cert_chain(client / identity / "client.crt", client / identity / "client.key")
    name = "worker-" + role
    conn = HTTPSConnection(name, 8443, context=ctx, timeout=10)
    try:
        with socket.create_connection((endpoint, 8443), timeout=10) as raw:
            conn.sock = ctx.wrap_socket(raw, server_hostname=name)
            conn.request("GET", path, headers={"Connection": "close"})
            with conn.getresponse() as response:
                return response.status
    except ssl.SSLError:
        return "rejected"
    finally:
        conn.close()


def verify(app, role):
    items = workers.inspect(app, role)
    require(set(items) == {"ingress", role}, "Missing independent worker")
    ingress = items["ingress"]
    transit = app.name + "_" + workers.NETWORK[role]
    private = workers.project_name(app, role) + "_private"
    require(set(ingress["NetworkSettings"]["Networks"]) == {private, transit}, "Unexpected gateway networks")
    require(set(items[role]["NetworkSettings"]["Networks"]) == {private}, "Unexpected worker network")
    for network, peers in ((transit, {app.containers()["traefik"]["Id"], ingress["Id"]}),
                           (private, {items[role]["Id"], ingress["Id"]})):
        info = json.loads(run("docker", "network", "inspect", network))[0]
        require(info["Internal"] and set(info["Containers"]) == peers, "Unexpected peer or egress path")
    for item in items.values():
        host = item["HostConfig"]
        require(not host["PortBindings"] and not host["Privileged"] and host["ReadonlyRootfs"]
                and host["LogConfig"]["Type"] == "none",
                "Worker port, privilege or log isolation failed")
        require(all(m["Type"] == "tmpfs" or (not m["RW"] and "docker.sock" not in str(m))
                    for m in item["Mounts"]), "Unexpected worker mount")
    if role == "comfyui":
        mounts = set(items[role]["HostConfig"]["Tmpfs"] or {})
        require(mounts == {"/tmp", "/work/input", "/work/output", "/work/user", "/work/temp"},
                "Unexpected working storage")
    endpoint = ingress["NetworkSettings"]["Networks"][transit]["IPAddress"]
    path = ROUTES[role][1]
    require(tls(app, role, endpoint, path, role) == 200, "Authenticated connection failed")
    require(tls(app, role, endpoint, path) in ("rejected", 400, 403), "Missing client certificate accepted")
    other = next(n for n in compute.ROLES if n != role)
    if workers.separate(app.cfg, other):
        require(tls(app, role, endpoint, path, other) in ("rejected", 400, 403), "Wrong client accepted")
    require(tls(app, role, endpoint, "/admin", role) == 404, "Unexpected gateway capability")
    print(role, "isolated networks, model and storage checks, mTLS identity and path restrictions passed")


def test_outage(app, role):
    before = app.containers()
    for key in compute.ROLES:
        idle(before[key], key)
    gateway = workers.inspect(app, role)["ingress"]["Id"]
    reservations = compute.claims()
    host, path = ROUTES[role]
    run("docker", "pause", gateway)
    try:
        conn = HTTPConnection(address(before["traefik"]), 8081, timeout=1)
        try:
            conn.request("GET", path, headers={"Host": host})
            with conn.getresponse() as response:
                require(response.status >= 500, "Paused gateway appeared available")
        except (TimeoutError, HTTPException):
            pass
        finally:
            conn.close()
    finally:
        run("docker", "unpause", gateway)
    run("docker", "stop", "--timeout", "10", gateway)
    try:
        snapshot = report(app, True)
        failed = [s for s in snapshot["services"] if s["state"] != "ready"]
        require(len(failed) == 1 and failed[0]["id"] == role
                and failed[0]["compute"]["issue"] == "route_failed", "Unexpected outage result")
        require(compute.claims() == reservations, "Disconnected worker lost its assignment")
    finally:
        run("docker", "start", gateway)
    wait_for(lambda: routes_ok(app, [role]), 45, "reconnected worker")
    current = app.containers()
    require(all(v["Id"] == current[n]["Id"] and v["State"]["StartedAt"] == current[n]["State"]["StartedAt"]
                for n, v in before.items()), "Unexpected replacement or fallback")
    print(role, "bounded timeout, disconnection, degraded reporting and reconnection passed")


def uncertain(app):
    """Lose an image submission response. Reconnect to the same worker and inspect synthetic history."""
    items = app.containers()
    worker = items["comfyui"]
    idle(worker, "comfyui")
    ip = address(items["traefik"])
    gateway = workers.inspect(app, "comfyui")["ingress"]["Id"]
    marker = "check-" + secrets.token_hex(16)
    graph = read_json(app.release / "docker/comfyui/workflows/generate.json")
    graph["6"]["inputs"]["text"] = PICTURE
    graph["3"]["inputs"]["seed"] = 78
    graph["9"]["inputs"]["filename_prefix"] = marker
    body = json.dumps({"prompt": graph, "client_id": marker})
    conn = HTTPConnection(ip, 8081, timeout=30)
    try:
        conn.request("POST", "/prompt", body, {"Host": "images.ai.test", "Content-Type": "application/json"})
        def submitted():
            queue = read(ip, "comfyui", "/api/queue")
            return marker in json.dumps(queue["queue_running"] + queue["queue_pending"])
        wait_for(submitted, 60, "one accepted synthetic job")
        # Deliberately discard the response. A disconnect must never cause a second POST.
    finally:
        conn.close()
    try:
        idle(worker, "comfyui")
    except Problem:
        print("Active job blocked the switch precondition")
    else:
        raise Problem("Job completed before the busy check. Repeat the drill with a longer workload.")
    run("docker", "stop", "--timeout", "10", gateway)
    try:
        require(app.containers()["comfyui"]["Id"] == worker["Id"], "Unexpected image failover")
    finally:
        run("docker", "start", gateway)
    wait_for(lambda: routes_ok(app, ["comfyui"]), 60, "same image gateway")

    def complete():
        rows = read(ip, "comfyui", "/api/history")
        matches = [job for job in rows.values() if marker in json.dumps(job["prompt"][2])]
        require(len(matches) <= 1, "Image job replay detected")
        if matches:
            require(matches[0]["status"]["completed"] and matches[0]["status"]["status_str"] == "success",
                    "Synthetic image job failed")
            return True
        return False

    wait_for(complete, 2700, "one result from the same worker")
    idle(worker, "comfyui")
    require(app.containers()["comfyui"]["Id"] == worker["Id"], "Worker changed during job")
    print("Uncertain submission completed exactly once on the original worker")


def transfer(app):
    """Keep an upgraded connection open and check the same transfer gate used by processor.sh."""
    import base64
    items = app.containers()
    connection = HTTPConnection(address(items["traefik"]), 8081, timeout=10)
    try:
        connection.request("GET", "/ws", headers={"Host": "images.ai.test", "Connection": "Upgrade",
                           "Upgrade": "websocket", "Sec-WebSocket-Version": "13",
                           "Sec-WebSocket-Key": base64.b64encode(secrets.token_bytes(16)).decode()})
        response = connection.getresponse()
        require(response.status == 101, "WebSocket upgrade failed")
        require(not no_connections(items["comfyui"], 8188), "Switch missed an open WebSocket")
        response.close()
    finally:
        connection.close()
    wait_for(lambda: no_connections(items["comfyui"], 8188), 45, "completed WebSocket")
    print("Open WebSocket prevented worker removal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=("dev", "deploy", "restore"))
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("--interrupt", action="store_true", help="Pause and stop only the isolated lab gateways")
    parser.add_argument("--uncertain", action="store_true", help="One synthetic job with a lost response")
    options = parser.parse_args()
    with locked(options.mode):
        project = Project(options.mode).existing()
        lab.guard(project)
        require(report(project, True)["healthy"], "Begin with a healthy lab")
        for name in compute.ROLES:
            require(workers.separate(project.cfg, name), "Configure both independent workers first")
            verify(project, name)
            if options.interrupt:
                test_outage(project, name)
        transfer(project)
        if options.uncertain:
            uncertain(project)
        require(report(project, True)["healthy"], "Recover the lab before continuing")
