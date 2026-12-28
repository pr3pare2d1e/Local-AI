"""Restore already commissioned GPU containers at boot. Never substitute a processor."""
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compute
from core import PORTS, ROOT, Problem, check_secret, docker_ready, locked, read_json, require, run
from processor import recovery_target
from project import Project


def start(project):
    require(ROOT == project.release, "Use the installed release for accelerator startup")
    records = read_json(project.applied)
    interrupted = None
    if project.journal.exists():
        # Never finish or reverse a selection at boot. A validated single-role
        # journal can leave that role's environment and receipt out of sync.
        check_secret(project.journal)
        journal = read_json(project.journal)
        recovery_target(journal, project.mode)
        require(project.cfg in (journal["before"], journal["after"]), "Mismatched processor journal")
        interrupted = journal["role"]
    else:
        require(records.get("compute") == compute.selected(project.cfg), "Processor receipt mismatch")
    current = project.containers()
    failed = []
    for name, item in compute.selected(project.cfg).items():
        if name == interrupted or not item["device"] or compute.external(project.cfg, name):
            continue
        try:
            require(records["compute"][name] == item, "Processor receipt mismatch")
            compute.verify_claim(project.cfg, name)
            info = current.get(name)
            receipt = records["services"][name]
            require(info and info["Id"] == receipt["container"] and info["Image"] == receipt["image"]
                    and compute.runtime_matches(info, item["device"]), "Check the installed GPU container")
            if not info["State"]["Running"]:
                compute.preflight(project.cfg, name)
                run("docker", "start", info["Id"], timeout=120)
        except (Problem, OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            failed.append(name)
    require(not failed, "GPU startup failed for " + ", ".join(failed) + ". Check status.sh on Ubuntu.")
    require(not interrupted, f"Interrupted change for {interrupted}. Use processor.sh recover on Ubuntu.")


if __name__ == "__main__":
    try:
        require(os.geteuid() == 0 and len(sys.argv) == 2 and sys.argv[1] in PORTS, "Invalid boot action")
        docker_ready(wait=True)
        with locked(sys.argv[1]):
            project = Project(sys.argv[1]).existing(check_data=False, modifying=False)
            project.verify_state(check_env=not project.journal.exists())
            start(project)
    except Problem as exc:
        sys.exit(str(exc))
