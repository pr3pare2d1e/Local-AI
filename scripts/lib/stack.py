"""CLI for the six Linux entry points. The runner cannot pass arbitrary arguments."""
import argparse
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import PORTS, SERVICES, Problem, check_host, docker_ready, locked, require, selected, targets
from project import Project
from probes import display, report


class Unique(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"Repeated option {option_string}")
        setattr(namespace, self.dest, values)


def binding_options(parser):
    from legacy_vbox import add_option
    parser.add_argument("--guest-port", type=int, action=Unique)
    parser.add_argument("--browser-port", type=int, action=Unique)
    add_option(parser)


def arguments(argv):
    action = argv[0]
    parser = argparse.ArgumentParser(prog=f"scripts/{action}.sh", allow_abbrev=False)
    parser.add_argument("--mode", choices=PORTS, action=Unique)
    if action == "install":
        binding_options(parser)
        parser.add_argument("--services", nargs="+", action=Unique, help="Partial selection for dev only")
        parser.add_argument("--add", nargs="+", action=Unique, help="Add services to a partial dev installation")
        parser.add_argument("--credential-file", action=Unique, help="Root-only JSON file in /run for initial setup")
        parser.add_argument("--yes", action="store_true")
    elif action in ("check", "status"):
        parser.add_argument("--json", action="store_true")
    elif action in ("restart-images", "deploy-images", "rebuild-images"):
        parser.add_argument("services", nargs="*")
    else:
        parser.error("Unknown action")
    args = parser.parse_args(argv[1:])
    args.mode = args.mode or "deploy"
    return action, args


def install(project, args):
    new = not project.manifest.exists()
    if args.add:
        require(not new and args.mode == "dev" and not args.services, "--add requires an existing dev installation")
    if new:
        project.prepare_new(args)
    else:
        project.existing()
        check_host(project.cfg)
        require(args.binding in (None, project.cfg["ip"]), "Use a separate installation to change binding")
        for name, key in [("guest_port", "port"), ("browser_port", "browser")]:
            value = getattr(args, name)
            require(value is None or value == project.cfg[key], "Cannot change installed ports implicitly")
        require(args.services is None or selected(args.services, args.mode) == project.enabled,
                "Cannot change installed selection implicitly")
    if args.add:
        print("Adding:", ", ".join(targets(args.add, SERVICES)))
    import compute
    require(not any(compute.external(project.cfg, r) for r in compute.ROLES),
            "Select local CPU before upgrading the full installation")
    project.preview(args.yes, args.add)
    if new:
        project.create(args.credential_file)
    elif args.add:
        project.expand(targets(args.add, SERVICES), args.credential_file)
    project.verify_state()
    if project.applied.exists():
        project.rollout(project.enabled, install=True)
    else:
        project.stage()
        project.prepare(project.enabled)
        project.deploy(project.enabled, install=True)
    display(report(project, True), False)
    print(f"Use sudo ./scripts/status.sh --mode {args.mode} and sudo ./scripts/check.sh --mode {args.mode}")


def main(argv):
    action, args = arguments(argv)
    require(os.geteuid() == 0, "Run with sudo inside Linux")
    docker_ready(wait=action == "install")
    read_only = action in ("status", "check")
    with locked(args.mode, shared=read_only):
        project = Project(args.mode)
        if action == "install":
            install(project, args)
            return 0
        project.existing(check_data=not read_only, modifying=not read_only)
        if read_only:
            result = report(project, action == "check")
            display(result, args.json)
            return 3 if action == "check" and not result["healthy"] else 0
        items = args.services
        if not items and os.isatty(0):
            items = input("Select one or more services (" + ", ".join(project.enabled) + ") or all: ").split()
        names = targets(items, project.enabled)
        import compute
        if any(compute.external(project.cfg, item) for item in names):
            raise Problem("Manage external workers on the worker host", 77)
        if action == "restart-images":
            project.restart(names)
        elif action == "rebuild-images":
            project.rebuild(names)
        else:
            project.rollout(names)
        print("Completed:", ", ".join(names))
        return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main(sys.argv[1:]))
    except Problem as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(exc.code)
    except subprocess.TimeoutExpired:
        sys.exit("Operation timed out. Check installed service status before retrying.")
    except (ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError, KeyError, TypeError) as exc:
        print("Stopped safely:", type(exc).__name__, file=sys.stderr)
        if isinstance(exc, ValueError) and str(exc).startswith(("Checksum mismatch", "Missing or wrong size")):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
