"""Park a complete, idle test installation between resource-intensive lab runs.

Stop just its guest containers and runner. Preserve any Windows reservation,
relay and worker. Full install.sh resume requires both roles on local CPU.
"""
import argparse
import http.client
import json
from pathlib import Path
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import SERVICES, locked, read_json, require, run
from probes import address
from project import Project
import compute
import job_gate
import remote
import worker_client
import workers


def windows_identity(app, receipt):
    row = worker_client.paired_registry(app.state)["active"]
    require(row and type(receipt.get("version")) is int and receipt["version"] == 1 and row == receipt["external"]
            and row["installation"] == app.cfg["id"]
            and row["device"] == compute.setting(app.cfg, "comfyui")["device"]
            and row["run"] == job_gate.assignment(app)
            and receipt["contract"] == workers.contract(app, "comfyui"),
            "Verify the paired Windows assignment before parking")
    return row


def park(mode):
    with locked(mode):
        app = Project(mode).existing()
        lab.guard(app)
        with job_gate.hold(app), job_gate.guard(app, "llama-cpp"):
            stop_guest(app)


def stop_guest(app):
    """Called with the mode and image admission locks held until the guest is parked."""
    before = app.containers()
    external = {r for r in compute.ROLES if compute.external(app.cfg, r)}
    local = set(SERVICES) - external
    applied = read_json(app.applied)["services"]
    require(set(before) == local and set(app.enabled) == set(applied) == set(SERVICES),
            "Only a complete lab may be parked")
    require(all(applied[name]["container"] == item["Id"] and applied[name]["image"] == item["Image"]
                for name, item in before.items()), "Resolve local service identity changes first")
    app.validate_owner()
    gateway = address(before["traefik"])

    def check(host, path):
        conn = http.client.HTTPConnection(gateway, 8081, timeout=15)
        try:
            conn.request("GET", path, headers={"Host": host})
            with conn.getresponse() as resp:
                require(resp.status == 200, "Cannot verify that " + host + " is idle")
                return json.load(resp)
        finally:
            conn.close()

    def assignments():
        return {role: remote.assignment(app, role, applied[role]) if compute.remote(app.cfg, role)
                else windows_identity(app, applied[role]) for role in external}

    identities = assignments()
    if "comfyui" in local:
        queue = check("images.ai.test", "/api/queue")
        require(not queue["queue_running"] and not queue["queue_pending"], "Wait for image jobs")
    if "llama-cpp" in local:
        slots = check("text.ai.test", "/slots")
        require(slots and not any(s["is_processing"] for s in slots), "Wait for chat jobs")
    gateways = [workers.inspect(app, role)["ingress"]["Id"] for role in before
                if workers.separate(app.cfg, role)]
    run("systemctl", "disable", "--now", app.unit, app.boot_unit, timeout=90)
    run("docker", "stop", *gateways, *(item["Id"] for item in before.values()), timeout=300)
    after = app.containers()
    require(set(after) == local and all(not after[s]["State"]["Running"] and after[s]["Id"] == c["Id"]
                                        for s, c in before.items()), "Inspect the parked containers")
    require(assignments() == identities, "Worker assignment changed")
    app.validate_owner()
    print("Stopped", app.name, "preserved", len(before), "guest containers and the verified owner volume")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("dev", "restore", "deploy"), required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    park(parser.parse_args().mode)
