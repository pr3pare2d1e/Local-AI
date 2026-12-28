"""Exercise the public Bash commands against complete, dedicated acceptance installations."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import ENV, ROOT, SERVICES, read_json, require, run
from project import Project
from probes import address, report


def snapshot(p):
    p.verify_state()
    return {s: (c["Id"], c["Image"], c["State"]["StartedAt"]) for s, c in p.containers().items()}


def inspectable(image):
    require(run("docker", "image", "inspect", "--format", "{{.Id}}", image) == image,
            "Running image no longer inspectable")
    require(run("docker", "history", "--no-trunc", "--format", "{{.ID}}", image),
            "Running image history unavailable")


def fingerprints(p):
    files = [p.manifest, p.state / "chat/key", p.state / "operator.hash", p.state / "search.key",
             p.state / "owner.ready", p.volume() / ".installation"]
    return [p.volume_name, *(hashlib.sha256(f.read_bytes()).digest() for f in files)]


def terminal_recovery(app):
    """Exercise the guest console even when the browser cannot reach Operations."""
    for service in ("backend", "traefik"):
        before = snapshot(app)
        gateway = address(app.containers()["traefik"])

        def get(host, path):
            conn = HTTPConnection(gateway, 8081, timeout=15)
            try:
                conn.request("GET", path, headers={"Host": host})
                with conn.getresponse() as response:
                    require(response.status == 200, "Unable to establish idle state")
                    return json.load(response)
            finally:
                conn.close()

        slots = get("text.ai.test", "/slots")
        jobs = get("images.ai.test", "/api/queue")
        require(slots and not any(item["is_processing"] for item in slots), "Wait for chat jobs")
        require(not jobs["queue_pending"] and not jobs["queue_running"], "Wait for image jobs")
        run("docker", "stop", "--time", "35", before[service][0], timeout=90)
        try:
            for script, expected in (("status", 0), ("check", 3)):
                result = subprocess.run([ROOT / "scripts" / (script + ".sh"), "--mode", app.mode, "--json"],
                                        cwd="/", env=ENV, capture_output=True, check=False, timeout=70)
                require(result.returncode == expected, "Wrong console exit status for " + script)
                data = json.loads(result.stdout)
                stopped = {s["id"] for s in data["services"] if s["state"] == "stopped"}
                require(not data["healthy"] and stopped == {service}, "Outage not correctly diagnosed")
        finally:
            run(ROOT / "scripts/restart-images.sh", "--mode", app.mode, service, timeout=675)
        after = snapshot(app)
        require(before[service][:2] == after[service][:2] and before[service][2] != after[service][2],
                "The console restart failed to retain the selected container")
        require(all(after[s] == before[s] for s in SERVICES if s != service), "Unexpected service restart")
        require(report(app, True)["healthy"], "Routes did not return")
        print("Terminal status, degraded check and restart passed for", service, "with all IDs preserved", flush=True)


def test(args):
    p = Project(args.mode).existing()
    target = lab.guard(p)
    require(set(p.enabled) == set(SERVICES) and report(p, True)["healthy"], "A healthy, complete project is required")
    before = snapshot(p)
    identity = fingerprints(p)
    if args.action == "terminal":
        terminal_recovery(p)
        require(identity == fingerprints(p), "Identity change during terminal recovery")
    elif args.action == "repeat-install":
        run(ROOT / "scripts/install.sh", "--mode", args.mode, "--yes", timeout=10800)
        again = Project(args.mode).existing()
        require(lab.guard(again) == target, "Lab changed during reinstall")
        require(fingerprints(again) == identity, "Installation identity, keys or volume changed")
        require(not (again.state / "chat/bootstrap").exists(), "First-run credential remained")
        again.validate_owner()
        after = snapshot(again)
        require(after == before, "An unchanged reinstall replaced or restarted a service")
        for _, image, _ in after.values():
            inspectable(image)
        print("Reinstall preserved all keys, volume, container IDs, image history and start times", flush=True)
    else:
        # Rebuild an actual service without touching chat. A changed source
        # revision may change the prepared digest. Neither rebuild nor restart
        # can apply that new digest to an existing container.
        service = "frontend"
        release = (p.release / "SOURCE.sha256").read_bytes()
        run(ROOT / "scripts/rebuild-images.sh", "--mode", args.mode, service, timeout=3600)
        pending = read_json(p.prepared)[service]["image"]
        print("Prepared", pending[7:19], "active", before[service][1][7:19], flush=True)
        require(snapshot(p) == before and (p.release / "SOURCE.sha256").read_bytes() == release,
                "Rebuild disturbed the installed services or release")
        inspectable(before[service][1])
        run(ROOT / "scripts/restart-images.sh", "--mode", args.mode, service, timeout=675)
        restarted = snapshot(p)
        require(restarted[service][:2] == before[service][:2] and restarted[service][2] != before[service][2],
                "Restart changed the image or did not restart")
        inspectable(before[service][1])
        run(ROOT / "scripts/deploy-images.sh", "--mode", args.mode, service, timeout=675)
        applied = snapshot(p)
        require(applied[service][0] != before[service][0] and applied[service][1] == pending,
                "Deployment did not apply the prepared image")
        inspectable(pending)
        inspectable(before[service][1])
        require(all(applied[s] == restarted[s] == before[s] for s in p.enabled if s != service),
                "An unrelated service was disturbed")
        require(fingerprints(p) == identity, "Unexpected identity change")
        print("Rebuild left services untouched. Restart retained", before[service][0][:12],
              "and deployment changed only frontend to", applied[service][0][:12])
    require(report(p, True)["healthy"], "Unhealthy after lifecycle exercise")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("dev", "deploy"), required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("action", choices=("repeat-install", "images", "terminal"))
    test(parser.parse_args())
