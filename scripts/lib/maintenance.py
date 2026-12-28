"""Terminal-only operations. No path from the recovery API to this module."""
import argparse
import hashlib
import json
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assets
import compute
import job_gate
import processor
import source
from core import (BASE, ENV, PORTS, SERVICES, Problem, check_secret, docker_ready, locked, read_json,
                  require, run, save, validate, wait_for)
from project import Project, WEBUI_SCHEMA, verify_schema
from probes import direct_ready, routes_ok
from stack import Unique, binding_options

BACKUPS = BASE / "backups"
FILES = ("installation.json", "applied.json", "operator.hash", "search.key", "chat/key",
         "owner.ready", "compose.env", "audit/actions.db")


def switch(project, variant):
    require("llama-cpp" in project.enabled, "No chat provider in this installation")
    require(not compute.external(project.cfg, "llama-cpp"), "Select CPU before changing the text model")
    before = project.cfg.copy()
    if before.get("model", "text") == variant:
        print("Already using", variant)
        return
    processor.installed(project)
    assets.prepare(variant, True)
    print("Replacing the chat model and matching projector only", flush=True)
    with locked("processors"), job_gate.guard(project, "llama-cpp"):
        processor.switch(project, "llama-cpp", {**before, "model": variant})
    print("Active:", project.env["TEXT_FILE"], "as local-assistant")


def check_backups_folder():
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    require(not BACKUPS.is_symlink() and BACKUPS.stat().st_uid == 0 and BACKUPS.stat().st_mode & 0o077 == 0,
            "Unsafe backup directory")


def archive_filter(member):
    if member.name.startswith(("webui/cache/embedding/", "webui/cache/whisper/")):
        return None
    require(member.isfile() or member.isdir(), "Backup contains unsupported links or special files")
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    return member


def encrypted_archive(project, recipient, path):
    with path.open("xb") as output:
        child = subprocess.Popen(["age", "-r", recipient], stdin=subprocess.PIPE, stdout=output, env=ENV)
        try:
            with tarfile.open(fileobj=child.stdin, mode="w|gz", compresslevel=2, dereference=False) as tar:
                for name in FILES:
                    file = project.state / name
                    require(file.is_file() and not file.is_symlink(), f"Missing backup component {name}")
                    if name == "applied.json" and any(compute.external(project.cfg, r) for r in compute.ROLES):
                        # Retain the release and selected processor for compatibility and
                        # explicit CPU restore, without transferring the live run identity.
                        recorded = read_json(file)
                        for role in compute.ROLES:
                            recorded["services"].get(role, {}).pop("external", None)
                        data = (json.dumps(recorded) + "\n").encode()
                        member = tarfile.TarInfo("settings/" + name)
                        member.mode, member.size = 0o600, len(data)
                        tar.addfile(member, BytesIO(data))
                        continue
                    tar.add(file, "settings/" + name, filter=archive_filter)
                tar.add(project.release, "release", filter=archive_filter)
                tar.add(project.volume(), "webui", filter=archive_filter)
            child.stdin.close()
            require(child.wait(timeout=120) == 0, "Encryption failed")
            output.flush()
            os.fsync(output.fileno())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=15)


def backup(project, recipient):
    require(set(project.enabled) == set(SERVICES), "Back up a complete installation")
    require(re.fullmatch("age1[0-9a-z]{58}", recipient), "Provide the public age X25519 recipient")
    check_backups_folder()
    name = project.name + "-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + ".tar.gz.age"
    final = BACKUPS / name
    temp = BACKUPS / (name + ".partial")
    require(not final.exists() and not temp.exists(), "Backup name already in use")
    containers = project.containers()
    local = [n for n in SERVICES if not compute.external(project.cfg, n)]
    require(set(containers) == set(local), "All local containers must be present before backup")
    active = [n for n in ("open-webui", "comfyui") if n in local and containers[n]["State"]["Running"]]
    if "comfyui" in active:
        # A client may time out while ComfyUI continues a CPU job.
        processor.idle(containers["comfyui"], "comfyui")
    project.private_routes(False)
    try:
        run("systemctl", "stop", project.unit, timeout=90)
        if active:
            run("docker", "stop", *(containers[n]["Id"] for n in active), timeout=180)
        project.validate_owner()
        encrypted_archive(project, recipient, temp)
        temp.rename(final)
        with final.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        save(BACKUPS / (name + ".sha256"), f"{digest}  {name}\n")
        print("Encrypted backup:", final, digest, flush=True)
    finally:
        run("systemctl", "start", project.unit)
        if active:
            run("docker", "start", *(containers[n]["Id"] for n in active), timeout=180)
        for service in active:
            wait_for(lambda: direct_ready(project, service), 600, service)
        project.validate_owner()
        project.private_routes(True)
    wait_for(lambda: routes_ok(project, local), 90, "post-backup local health")
    for role in compute.ROLES:
        if compute.external(project.cfg, role) and not direct_ready(project, role):
            print("Backup complete. Check the remote worker separately:", role)


def unpack(stream, folder, budget):
    """Allow regular files and directories only. Never execute scripts from an archive."""
    seen = set()
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for item in archive:
            rel = PurePosixPath(item.name)
            require(rel.parts and rel.parts[0] in {"settings", "webui", "release"}
                    and ".." not in rel.parts and not rel.is_absolute() and rel not in seen,
                    "Unsafe or duplicate archive member")
            seen.add(rel)
            target = folder / rel
            require(0 <= item.size <= budget, "Insufficient restore space")
            budget -= item.size
            if item.isdir():
                target.mkdir(mode=0o700, exist_ok=True, parents=True)
            else:
                require(item.isfile() and not item.issparse(), "Archive contains a link or special file")
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with archive.extractfile(item) as reader, target.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, 1024 * 1024)


def compatible_release(folder, applied):
    """Verify the recorded snapshot and every runtime input against trusted local code."""
    manifest = (folder / "SOURCE.sha256").read_bytes()
    require(source.digest(manifest) == applied["release"], "Backup release digest mismatch")
    expected = {name: source.digest(data) for name, data, _ in source.entries()
                if name.startswith(("backend/", "frontend/", "docker/", "models/", "runner/", "scripts/", "windows/"))}
    stored = {}
    for line in manifest.decode("utf-8").splitlines():
        digest, sep, name = line.partition("  ")
        rel = PurePosixPath(name)
        require(sep and re.fullmatch(r"[0-9a-f]{64}", digest) and name and rel.as_posix() == name
                and ".." not in rel.parts and not rel.is_absolute() and name not in stored,
                "Malformed backup release manifest")
        file = folder / rel
        require(file.is_file() and not file.is_symlink() and file.stat().st_size <= 4 * 1024**2
                and source.digest(file.read_bytes()) == digest, "Backup release file checksum failed")
        stored[name] = digest
    for name, digest in expected.items():
        require(stored.get(name) == digest, "Use the same trusted release for restore. Mismatch in " + name)
    required = {name for name in stored if name.startswith(("backend/", "frontend/", "docker/", "models/",
                                                           "runner/", "scripts/", "windows/"))}
    require(required == set(expected), "The backup uses different runtime files")
    workflows = {Path(name).name: digest for name, digest in stored.items()
                 if name.startswith("docker/comfyui/workflows/") and name.endswith(".json")}
    require(applied["workflows"] == workflows, "Backup workflow version mismatch")


def inspect_restore(folder):
    saved = folder / "settings"
    for name in FILES:
        check_secret(saved / name)
    identity = read_json(saved / "installation.json")
    validate(identity, identity["mode"])
    require(identity.get("services") == list(SERVICES), "Incomplete backup")
    require((folder / "webui/.installation").read_text() == identity["id"], "Wrong backup data marker")
    require((saved / "owner.ready").read_text() == identity["id"], "Wrong backup owner marker")
    require((folder / "webui/webui.db").is_file(), "Missing database")
    with sqlite3.connect(f"file:{folder}/webui/webui.db?mode=ro", uri=True) as db:
        require(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "Database is damaged")
        verify_schema(db)
        require(db.execute('SELECT role FROM "user"').fetchall() == [("admin",)], "Owner mismatch")
    applied = read_json(saved / "applied.json")
    require(applied.get("compute", compute.selected(identity)) == compute.selected(identity),
            "Inconsistent backup processor settings")
    require(applied.get("schema", WEBUI_SCHEMA) == WEBUI_SCHEMA, "Use a compatible database release")
    require(set(applied["services"]) == set(SERVICES) and applied["mode"] == identity["mode"]
            and applied["model"] == identity.get("model", "text"), "Incomplete or inconsistent release metadata")
    compatible_release(folder / "release", applied)
    return identity


def restore(project, args):
    require(not project.state.exists(), "Restore refuses to overwrite an existing installation")
    check_backups_folder()
    key = Path(args.identity)
    require(key.is_absolute() and key.resolve().is_relative_to(Path("/run")), "Use a root-only identity under /run")
    check_secret(key)
    archive = Path(args.archive)
    require(archive.is_absolute() and archive.resolve().parent == BACKUPS and not archive.is_symlink(),
            "Put the encrypted archive in the guest backup directory")
    check_secret(archive)
    with archive.open("rb") as encrypted:
        require(hashlib.file_digest(encrypted, "sha256").hexdigest() == args.sha256, "Encrypted archive checksum failed")
    args.services = None
    project.prepare_new(args)
    project.preview(args.yes)
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=BASE) as tmp:
        folder = Path(tmp)
        with subprocess.Popen(["age", "--decrypt", "-i", key, archive], env=ENV, stdout=subprocess.PIPE) as child:
            try:
                unpack(child.stdout, folder, shutil.disk_usage(BASE).free - 4 * 1024**3)
                while child.stdout.read(1024 * 1024):
                    pass
                require(child.wait(timeout=120) == 0, "Archive authentication failed")
            finally:
                if child.poll() is None:
                    child.kill()
        identity = inspect_restore(folder)
        if any(item != compute.choice() for item in compute.selected(identity).values()):
            require(args.local_cpu, "Confirm --local-cpu to restore without GPU assignments or worker keys")
        project.adopt({**project.cfg, "model": identity.get("model", "text")})
        project.state.mkdir(mode=0o700)
        save(project.manifest, json.dumps(project.cfg, indent=2) + "\n")
        for name in ("chat", "audit", "search", "routes"):
            (project.state / name).mkdir()
        (project.state / "routes").chmod(0o755)
        for name in ("operator.hash", "search.key", "chat/key", "audit/actions.db"):
            path = project.state / name
            shutil.copyfile(folder / "settings" / name, path)
            path.chmod(0o600)
        os.chown(project.state / "operator.hash", 0, 27021)
        (project.state / "operator.hash").chmod(0o440)
        project.provision(["comfyui"], {})
        run("docker", "volume", "create", "--label", "io.localai.install=" + project.cfg["id"],
            "--label", "io.localai.project=" + project.name, project.volume_name)
        volume = project.volume()
        require(not any(volume.iterdir()), "Restore destination is not empty")
        shutil.copytree(folder / "webui", volume, dirs_exist_ok=True)
        save(volume / ".installation", project.cfg["id"])
        save(project.state / "owner.ready", project.cfg["id"])
        shutil.copyfile(folder / "settings/applied.json", project.state / "backup-release.json")
    project.verify_state()
    project.stage()
    project.prepare(project.enabled)
    project.deploy(project.enabled, install=True)
    print("Restored", project.env["CHAT_ORIGIN"], project.env["PLATFORM_ORIGIN"])


def main(argv):
    require(os.geteuid() == 0, "Run as root in Linux")
    action = argv[0]
    parser = argparse.ArgumentParser(prog="scripts/maintenance/" + action + ".sh", allow_abbrev=False)
    parser.add_argument("--mode", choices=("deploy", "restore") if action == "restore" else PORTS, action=Unique)
    if action == "backup":
        parser.add_argument("--recipient", required=True, action=Unique)
    elif action == "model":
        parser.add_argument("model", choices=("text", "alternative"))
    elif action == "restore":
        for option in ("archive", "identity", "sha256"):
            parser.add_argument("--" + option, required=True, action=Unique)
        binding_options(parser)
        parser.add_argument("--local-cpu", action="store_true")
        parser.add_argument("--yes", action="store_true")
    else:
        raise Problem("Unknown maintenance action")
    args = parser.parse_args(argv[1:])
    docker_ready(wait=action == "restore")
    mode = args.mode or ("restore" if action == "restore" else "deploy")
    with locked(mode):
        project = Project(mode)
        if action == "restore":
            restore(project, args)
        elif action == "model":
            switch(project.existing(), args.model)
        else:
            project.existing()
            with job_gate.hold(project), job_gate.guard(project, "llama-cpp"):
                backup(project, args.recipient)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main(sys.argv[1:])
    except Problem as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(exc.code)
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError, tarfile.TarError) as exc:
        sys.exit("Maintenance stopped. Check the private operation log and state. " + type(exc).__name__)
