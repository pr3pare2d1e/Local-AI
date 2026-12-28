"""Audit a complete Linux deployment without copying any secret or log text to reports."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/lib"))
from core import ENV, PORTS, SERVICES, pairs, read_json, run
from project import Project, WEBUI_SCHEMA
from probes import report
import compute
import remote
import workers


def control_request(path, pid):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(55)
        client.connect(str(path))
        peer, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        assert uid == 0 and peer == pid
        client.sendall(b'{"op":"status"}\n')
        with client.makefile("rb") as response:
            line = response.readline(32769)
        assert len(line) <= 32768 and line.endswith(b"\n")
        return json.loads(line, object_pairs_hook=pairs)


def operations_status(app):
    """Prove each listener belongs to the intended unit. Neither probe requests a change."""
    folder = Path(app.env["SOCKET_DIR"])
    assert not folder.is_symlink() and folder.stat().st_uid == 0 and folder.stat().st_gid == 27021
    assert stat.S_IMODE(folder.stat().st_mode) == 0o750
    status = None
    for kind in ("runner", "selector"):
        unit = f"{app.name}-{kind}.service"
        assert run("systemctl", "is-active", unit) == "active"
        assert run("systemctl", "is-enabled", unit) == "enabled"
        template = app.release / "runner" / f"localai-{kind}.service.in"
        installed = Path("/etc/systemd/system") / unit
        assert installed.read_text() == template.read_text().replace("@MODE@", app.mode)
        path = folder / f"{kind}.sock"
        assert path.is_socket() and not path.is_symlink()
        info = path.stat()
        assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (0, 27021, 0o660)
        pid = int(run("systemctl", "show", unit, "--property=MainPID", "--value"))
        reply = control_request(path, pid)
        if kind == "selector":
            assert reply == {"ok": False, "error": "denied"}
        else:
            # A simultaneous dashboard poll may already hold the runner.
            for _ in range(5):
                if reply != {"ok": False, "error": "busy"}:
                    break
                time.sleep(1)
                reply = control_request(path, pid)
            assert reply.get("ok") is True
            status = reply["status"]
    assert status and status["mode"] == app.mode and status["healthy"] and status["complete"]
    assert len(status["services"]) == len(SERVICES)
    assert {row["id"] for row in status["services"]} == set(SERVICES)
    return status


def check_selection(app, role, row):
    assert row["state"] == "ready" and row["ready"] and row["running"]
    current, settings = row["compute"], compute.setting(app.cfg, role)
    assert current["model"] == ("SD-Turbo" if role == "comfyui" else
                                "Qwen3.5 2B" if app.cfg.get("model") == "alternative" else "Qwen3.5 0.8B")
    assert current["processor"] == settings["processor"] and current["device"] == settings["device"]
    assert current["issue"] is None
    assert current.get("selector") == remote.selector(app, role)
    if "standby" in current:
        assert current["processor"] == "cpu" and current["location"] == "local" and current["selector"]
        assert current["standby"] in ("ready", "busy", "offline", "incompatible")
    if current.get("selector") and role == "comfyui":
        assert current["pending"] is False
    if compute.remote(app.cfg, role):
        assert current["location"] == "external" and row["route"] is True
        assert current["activity"] == "idle" and current["cache"] == "verified"
        assert type(current["proven"]) is bool
        # A healthy restart may still be waiting for its first real job.
        assert current["effective"] == ("cuda" if current["proven"] else None)
    else:
        assert current["location"] == settings["location"]
        assert current["effective"] == current["processor"]


def inspect(mode, offline):
    app = Project(mode).existing()
    app.validate_owner()
    applied = read_json(app.applied)
    containers = app.containers()
    external = {name for name in compute.ROLES if compute.external(app.cfg, name)}
    assert set(applied["services"]) == set(app.enabled) == set(SERVICES)
    assert set(containers) == set(SERVICES) - external
    assert applied["release"] == hashlib.sha256((app.release / "SOURCE.sha256").read_bytes()).hexdigest()
    assert applied["schema"] == WEBUI_SCHEMA
    assert all(c["State"]["Running"] for c in containers.values())
    assert not (app.state / "chat/bootstrap").exists()
    dashboard = operations_status(app)
    for row in dashboard["services"]:
        if row["id"] in compute.ROLES:
            check_selection(app, row["id"], row)
    for file in app.release.rglob("*"):
        s = file.stat()
        assert s.st_uid == 0 and not (s.st_mode & 0o022) and not file.is_symlink()
        if file.suffix == ".sh":
            assert stat.S_IMODE(s.st_mode) == 0o755
    values = [(app.state / name).read_bytes().strip() for name in ("operator.hash", "chat/key", "search.key")]
    assert all(len(v) >= 32 for v in values)

    def check(data, label):
        assert not any(v in data for v in values), label + " contains an installation secret"
        assert not re.search(rb'(?i)authorization:\s*bearer\s+\S+|WEBUI_ADMIN_PASSWORD=\S+|AGE-SECRET-KEY-1\w+',
                             data), label + " contains apparent credentials"

    check(app.applied.read_bytes(), "installed manifest")
    check((app.state / "operation.log").read_bytes(), "operator log")
    records = {}
    for role in sorted(external):
        receipt = applied["services"][role]
        assert type(receipt["version"]) is int and receipt["version"] == 1
        assert re.fullmatch("[0-9a-f]{64}", receipt["revision"]) and receipt["deployed"]
        assert receipt["contract"] == workers.contract(app, role)
        if compute.remote(app.cfg, role):
            assert set(receipt) == {"revision", "contract", "deployed", "version"}
            assert applied["compute"][role] == compute.setting(app.cfg, role)
            health = remote.request(app, role)
            generation = remote.validate_health(app, role, health)
            assert health["jobs"] == 0
            records[role] = {"location": "remote", "run": generation[:12], "contract": receipt["contract"][:12],
                             "proven": remote.proven(health, role)}
            continue
        assert role == "comfyui"
        from worker_client import paired_registry
        assert set(receipt) == {"revision", "external", "contract", "deployed", "version"}
        identity = paired_registry(app.state)["active"]
        assert identity and receipt["external"] == identity
        assert identity["installation"] == app.cfg["id"]
        assert identity["device"] == compute.setting(app.cfg, "comfyui")["device"]
        records["comfyui"] = {"location": "external", "run": identity["run"][:12],
                              "contract": receipt["contract"][:12]}
    for name, c in sorted(containers.items()):
        check(json.dumps(c["Config"]).encode(), name)
        assert c["Image"] == applied["services"][name]["image"]
        assert c["Id"] == applied["services"][name]["container"]
        assert c["HostConfig"]["Privileged"] is False
        assert not any("docker.sock" in str(m) for m in c["Mounts"])
        bindings = c["HostConfig"]["PortBindings"] or {}
        if name == "traefik":
            assert bindings == {"8080/tcp": [{"HostIp": app.cfg["ip"], "HostPort": str(app.cfg["port"])}]}
        else:
            assert bindings == {}
        shared = [m for m in c["Mounts"] if Path(m["Source"]).is_relative_to(app.cfg["source"])]
        if mode == "dev" and name in ("backend", "frontend"):
            assert shared and all(not m["RW"] for m in shared)
        else:
            assert not shared
        if name == "backend":
            assert all(not m["RW"] for m in c["Mounts"] if m["Type"] == "bind")
            assert any(m["Source"] == app.env["SOCKET_DIR"] and m["Destination"] == "/run/operations"
                       and m["Type"] == "bind" for m in c["Mounts"])
            assert c["Config"]["User"] == "1000:1000" and "27021" in c["HostConfig"]["GroupAdd"]
            if mode != "dev":
                assert c["Config"]["Cmd"] == ["node", "dist/index.js"]
        if name == "frontend" and mode != "dev":
            assert c["Config"]["Entrypoint"][0] == "nginx"
        if name == "open-webui":
            networks = set(c["NetworkSettings"]["Networks"])
            assert networks == {app.name + "_chat"} | (set() if offline else {app.name + "_webfetch"})
            for env in ("WEBUI_URL", "CORS_ALLOW_ORIGIN"):
                assert env + "=" + app.env["CHAT_ORIGIN"] in c["Config"]["Env"]
        if name in ("llama-cpp", "comfyui"):
            assert len(c["NetworkSettings"]["Networks"]) == 1
            assert compute.runtime_matches(c, compute.setting(app.cfg, name)["device"])
            if workers.separate(app.cfg, name):
                assert workers.connected(app, name)
                gateway = workers.inspect(app, name)["ingress"]
                for item in (c, gateway):
                    assert item["HostConfig"]["LogConfig"]["Type"] == "none"
                    assert not item["HostConfig"]["PortBindings"] and not item["HostConfig"]["Privileged"]
                    assert all(not m["RW"] for m in item["Mounts"] if m["Type"] == "bind")
                    assert all("docker.sock" not in str(m) for m in item["Mounts"])
                assert c["Config"]["Labels"]["io.localai.contract"] == workers.contract(app, name)
        # Use image IDs, never untrusted output as a command. Include stderr for container logs.
        for cmd in (["image", "inspect", c["Image"]], ["history", "--no-trunc", c["Image"]],
                    ["logs", "--tail", "5000", c["Id"]]):
            if cmd[0] == "logs" and workers.separate(app.cfg, name):
                continue  # No log driver on either side of an independent worker.
            result = subprocess.run(["docker", *cmd], env=ENV, cwd="/", timeout=60,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            assert result.returncode == 0, name + " failed Docker " + cmd[0] + " audit"
            check(result.stdout, name + " " + cmd[0])
        records[name] = {"container": c["Id"][:12], "image": c["Image"][7:19]}
    result = report(app, True)
    assert result["complete"] and result["healthy"]
    assert {s["id"] for s in result["services"]} == set(SERVICES)
    for row in result["services"]:
        role = row["id"]
        if role in compute.ROLES:
            check_selection(app, role, row)
            if compute.remote(app.cfg, role):
                assert row["compute"]["proven"] == records[role]["proven"]
    print(json.dumps({"mode": mode, "release": applied["release"], "services": records,
                      "schema": WEBUI_SCHEMA, "ready": True, "offline": offline}, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=PORTS, default="deploy")
    parser.add_argument("--offline", action="store_true", help="Expect WebUI to have no external network")
    args = parser.parse_args()
    if not __debug__ or os.geteuid() != 0:
        sys.exit("Run with sudo and Python assertions enabled")
    inspect(args.mode, args.offline)
