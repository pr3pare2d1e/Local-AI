"""One controlled recovery exercise. Never expose these test actions through Fastify."""
import argparse
import json
from pathlib import Path
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import SERVICES, check_secret, locked, read_json, require, run, save
from probes import report
from project import Project


def identities(containers):
    return {s: [c["Id"], c["Image"], c["State"]["StartedAt"]] for s, c in containers.items()}


def exercise(mode, action, target):
    with locked(mode):
        app = Project(mode).existing()
        containers = app.containers()
        lab.guard(app)
        require(set(containers) == set(SERVICES), "Use a dedicated complete lab installation")
        snapshot = Path("/run") / f"{app.name}-{target}-recovery.json"
        now = identities(containers)
        if action in ("stop", "record"):
            require(report(app, True)["healthy"], "Begin with all services ready")
            save(snapshot, json.dumps(now))
            print("Before", target, "container IDs", {s: c[0][:12] for s, c in now.items()})
            if action == "stop":
                run("docker", "stop", "--time", "30", now[target][0], timeout=85)
                result = report(app, True)
                unavailable = {s["id"]: s["state"] for s in result["services"] if s["state"] != "ready"}
                require(unavailable == {target: "stopped"}, "Unexpected outage state " + str(unavailable))
                print("Only", target, "is offline. Recover from Operations or restart-images.sh.")
            return
        check_secret(snapshot)
        before = read_json(snapshot)
        require(set(before) == set(now), "Different inventory")
        for name, item in now.items():
            require(item[:2] == before[name][:2], "Image or container changed for " + name)
            require((item[2] != before[name][2]) == (name == target), "Unexpected restart state " + name)
        require(report(app, True)["healthy"], "Readiness not restored")
        print("All seven IDs and images preserved. Only", target, "has a new start time and all routes work.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("dev", "deploy"), required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("action", choices=("stop", "record", "verify"))
    parser.add_argument("service", choices=("open-webui", "llama-cpp", "comfyui", "searxng"))
    args = parser.parse_args()
    exercise(args.mode, args.action, args.service)
