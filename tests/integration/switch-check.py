"""Rehearse a failed change and command interruption on an idle synthetic CPU lab."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
import compute
from core import Problem, ROOT, locked, require
from probes import report
import processor
from project import Project


def identities(project):
    return {name: (item["Id"], item["State"]["StartedAt"]) for name, item in project.containers().items()}


def rehearse(mode, role, interruption):
    with locked(mode), locked("processors"):
        app = Project(mode).existing()
        lab.guard(app)
        require(str(ROOT) == app.cfg["source"], "Use the installed lab working copy")
        require(report(app, True)["healthy"], "Begin with healthy providers")
        require(all(spec["processor"] == "cpu" for spec in compute.selected(app.cfg).values()),
                "This rehearsal requires both roles on CPU")
        processor.installed(app)
        before = json.loads(json.dumps(app.cfg))
        previous = identities(app)
        volume = app.volume_name
        reservations = compute.claims()
        target = "local" if compute.setting(app.cfg, role)["location"] == "worker" else "worker"
        candidate = processor.configured(app.cfg, role, "cpu", None, target)
        # The real route, container stop, reservation, start and rollback are exercised.
        # Intercept only the first readiness callback after creating the new worker.
        original = app.wait_ready
        errors = []

        def startup(name, seconds):
            if not errors:
                errors.append(name)
                if interruption:
                    raise KeyboardInterrupt
                raise Problem("synthetic failure before publishing")
            return original(name, seconds)

        with patch.object(app, "wait_ready", side_effect=startup):
            try:
                processor.switch(app, role, candidate)
            except KeyboardInterrupt:
                if not (interruption and errors):
                    raise
            except Problem as exc:
                if interruption or str(exc) != "synthetic failure before publishing":
                    raise
            else:
                raise Problem("Synthetic failure was not seen")
        require(errors == [role] and app.journal.exists() == interruption, "Wrong journal state")

    if interruption:
        try:
            Project(mode).existing()
        except Problem as exc:
            require("Interrupted processor switch" in str(exc), "Unexpected reason for refusal")
        else:
            raise Problem("Mutation was not blocked")
        snapshot = report(Project(mode).existing(check_data=False, modifying=False), True)
        item = next(service for service in snapshot["services"] if service["id"] == role)
        require(item["compute"]["issue"] == "switching" and not snapshot["healthy"], "Interrupted change hidden")
        subprocess.run([ROOT / "scripts/maintenance/processor.sh", "--mode", mode, "recover"],
                       check=True, timeout=1200)
    after = Project(mode).existing()
    require(after.cfg == before and volume == after.volume_name and compute.claims() == reservations,
            "Role, volume or claim changed")
    require(report(after, True)["healthy"] and not after.journal.exists(), "Rollback failed")
    after.validate_owner()
    now = identities(after)
    require(now.keys() == previous.keys() and {n for n in now if now[n] != previous[n]} == {role},
            "Unexpected side effects on other services")
    print("Recovered", role, "from", "interruption" if interruption else "startup failure",
          "with the same selection, claims, volume and unrelated services")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=("dev", "deploy", "restore"))
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("role", choices=compute.ROLES)
    parser.add_argument("--interrupt", action="store_true")
    options = parser.parse_args()
    rehearse(options.mode, options.role, options.interrupt)
