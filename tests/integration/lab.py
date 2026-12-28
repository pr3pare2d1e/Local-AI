"""Identity checks for disposable Hyper-V lab exercises. Never create or auto-enrol a target."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import sys
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
RECORDS = Path("/etc/localai-lab")
DMI = Path("/sys/class/dmi/id")
MODES = ("dev", "deploy", "restore")
MACHINE = {"purpose", "lab_id", "vm_id", "disk_id", "switch_id"}
TARGET = {"machine", "mode", "bios_uuid", "installation", "volume", "release", "port", "ai", "platform"}
TAIL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def pairs(values):
    unique = dict(values)
    check(len(values) == len(unique), "Duplicate lab setting")
    return unique


def identifier(value):
    return isinstance(value, str) and str(UUID(value)) == value and UUID(value).int != 0


def machine(value):
    check(isinstance(value, dict) and set(value) == MACHINE
          and value["purpose"] == "localai-disposable-lab-v1"
          and isinstance(value["lab_id"], str) and re.fullmatch("[0-9a-f]{32}", value["lab_id"])
          and int(value["lab_id"], 16) != 0, "Expected a dedicated lab ID")
    ids = [value[key] for key in ("vm_id", "disk_id", "switch_id")]
    check(all(identifier(v) for v in ids) and len(set(ids)) == 3, "Invalid VM, disk or switch identity")
    return value


def validate(row, mode):
    check(isinstance(row, dict) and set(row) == TARGET and mode in MODES and row["mode"] == mode
          and identifier(row["bios_uuid"]) and isinstance(row["installation"], str)
          and re.fullmatch("[a-f0-9]{24}", row["installation"]) and isinstance(row["release"], str)
          and re.fullmatch("[a-f0-9]{64}", row["release"]), "Invalid lab installation")
    short = machine(row["machine"])["lab_id"][:12]
    check(row["volume"] == f"localai-{mode}-webui-{row['installation']}"
          or mode == "dev" and row["volume"] is None, "Unexpected lab volume")
    port = row["port"]
    check(type(port) is int and 1024 <= port <= 65535, "Unexpected lab port")
    sites = row["ai"], row["platform"]
    if sites != (f"http://ai.localhost:{port}", f"http://platform.localhost:{port}"):
        prefix = f"https://la-{short}-{mode}-"
        check(all(isinstance(s, str) for s in sites), "Expected two lab origins")
        tail = sites[0][len(prefix + "chat."):]
        check(re.fullmatch(TAIL, tail) and sites == (prefix + "chat." + tail, prefix + "ops." + tail),
              "Use two exact lab HTTPS origins on the same tailnet")
    return row


def read(path):
    check(path.is_absolute() and path.resolve() == path and path.is_file()
          and 0 < path.stat().st_size <= 8192, "Expected a small private lab record")
    return json.loads(path.read_bytes(), object_pairs_hook=pairs)


def digest(row):
    return sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def identity(project, row, vendor, product, bios, hostname, release, applied, marker):
    """Compare independent observed values. Neither a mode flag nor an HTTP port proves ownership."""
    validate(row, project.mode)
    short = row["machine"]["lab_id"][:12]
    check(vendor == "Microsoft Corporation" and product == "Virtual Machine"
          and bios == row["bios_uuid"] and hostname == "localai-lab-" + short,
          "Refusing an unrecognized guest")
    cfg = project.cfg
    check(cfg["mode"] == project.mode == applied["mode"] and cfg["project"] == "localai-" + project.mode
          and cfg["id"] == row["installation"] and row["release"] == release == applied["release"],
          "Wrong installation or release")
    check(cfg["ip"] == applied["bind"] == "127.0.0.1"
          and cfg["browser"] == cfg["port"] == row["port"] == applied["guestPort"] == applied["browserPort"]
          and row["ai"] == project.env["CHAT_ORIGIN"] == applied["chatOrigin"]
          and row["platform"] == project.env["PLATFORM_ORIGIN"] == applied["operationsOrigin"],
          "Lab listener or browser origin changed")
    if "open-webui" in project.enabled:
        check(row["volume"] == project.volume_name and row["volume"] is not None
              and marker == row["installation"], "Foreign data volume or marker")
    else:
        check(row["volume"] is None and marker is None, "Missing lab data volume")
    return digest(row)


def verified_release(project):
    import source
    manifest = project.release / "SOURCE.sha256"
    check(manifest.resolve() == manifest and manifest.stat().st_uid == 0, "Untrusted lab manifest")
    lines = []
    for name, body, permissions in source.entries():
        target = project.release / name
        check(target.resolve() == target and target.is_file() and target.stat().st_uid == 0
              and target.stat().st_mode & 0o777 == permissions and target.read_bytes() == body,
              "Lab working copy and trusted release differ")
        lines.append(source.digest(body) + "  " + name + "\n")
    data = "".join(lines).encode()
    check(manifest.read_bytes() == data, "Stale lab release manifest")
    return source.digest(data)


def guard(project):
    from core import BASE, Problem, check_secret, read_json
    try:
        check(os.geteuid() == 0 and project.mode in MODES and project.state == BASE / project.mode
              and project.release == project.state / "release", "Require a local lab installation")
        path = RECORDS / (project.mode + ".json")
        check(RECORDS.resolve() == RECORDS and RECORDS.stat().st_uid == 0
              and RECORDS.stat().st_mode & 0o077 == 0, "Use a private lab directory")
        check_secret(path)
        check_secret(RECORDS / "machine.json")
        row = validate(read(path), project.mode)
        check(row["machine"] == machine(read(RECORDS / "machine.json")), "Stale lab machine identity")
        check_secret(project.manifest)
        check_secret(project.applied)
        check(read_json(project.manifest) == project.cfg, "Installation changed during lab check")
        marker = None
        if "open-webui" in project.enabled:
            file = project.volume() / ".installation"
            check(file.resolve() == file and file.is_file(), "Missing lab marker")
            marker = file.read_text()
        def field(name):
            return (DMI / name).read_text().strip()
        return identity(project, row, field("sys_vendor"), field("product_name"), field("product_uuid").lower(),
                        socket.gethostname(), verified_release(project), read_json(project.applied), marker)
    except (ValueError, TypeError, KeyError, OSError, Problem) as exc:
        raise Problem("Refusing unregistered or changed lab. Check the VM, release, volume and origins.") from exc


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    commands = parser.add_subparsers(required=True, dest="action")
    host = commands.add_parser("host")
    host.add_argument("directory", type=Path)
    host.add_argument("mode", choices=MODES, nargs="?")
    guest = commands.add_parser("check")
    guest.add_argument("mode", choices=MODES)
    args = parser.parse_args()
    if args.action == "host":
        current = machine(read(args.directory / "machine.json"))
        result = {"machine": current}
        if args.mode:
            row = validate(read(args.directory / (args.mode + ".json")), args.mode)
            check(current == row["machine"], "Stale host lab identity")
            result.update(digest=digest(row), ai=row["ai"], platform=row["platform"], mode=args.mode)
        print(json.dumps(result))
    else:
        sys.path.insert(0, str(ROOT / "scripts/lib"))
        from project import Project
        print(guard(Project(args.mode).existing()))


if __name__ == "__main__":
    main()
