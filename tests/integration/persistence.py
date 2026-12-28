"""Read-only evidence of a lab model replacement, cold boot and separate restore.

Checkpoints are private to the guest, outside the backed up data. Only counts,
service IDs and the reviewed release digest are written to standard output.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import ROOT, SERVICES, check_secret, read_json, require, save
from project import Project
from probes import report
import compute

# Ignore activity times and transient editor state. Include the transcript,
# attached file IDs, folder scope, saved evidence and the actual file bytes.
TABLES = {
    "user": "id, role, email",
    "auth": "id, password",
    "memory": "id, user_id, folder_id, content, type",
    "folder": "id, user_id, name, parent_id, data",
    "knowledge": "id, user_id, name, description",
    "knowledge_file": "id, knowledge_id, directory_id, file_id",
    "chat": "id, user_id, folder_id, title",
    "chat_message": "id, chat_id, parent_id, role, content, output, files, sources",
    "file": "id, user_id, filename, hash, path",
}


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


@contextmanager
def database(app, volume, parked):
    dbfile = volume / "webui.db"
    require(dbfile.is_file() and not dbfile.is_symlink(), "Missing or unexpected database")
    if not parked:
        yield dbfile
        return
    # A cleanly stopped writer can still leave committed rows in its WAL.
    # Read a private copy so SQLite can rebuild the transient shared-memory
    # index without making a single write to the source volume.
    with tempfile.TemporaryDirectory(dir=app.state, prefix=".check-db-") as temporary:
        dest = Path(temporary) / dbfile.name
        shutil.copyfile(dbfile, dest)
        wal = volume / "webui.db-wal"
        if wal.exists():
            require(wal.is_file() and not wal.is_symlink(), "Unexpected database journal")
            shutil.copyfile(wal, dest.parent / wal.name)
        yield dest


def contents(app, parked):
    volume = app.volume()
    facts = {}
    with database(app, volume, parked) as dbfile:
        db = sqlite3.connect(f"file:{dbfile}?mode=ro", uri=True)
        try:
            db.execute("BEGIN")
            require(db.execute("PRAGMA quick_check").fetchone() == ("ok",), "Database check failed")
            for name, fields in TABLES.items():
                rows = list(db.execute(f'SELECT {fields} FROM "{name}" ORDER BY id'))
                require(rows, "Need synthetic fixtures in " + name)
                facts[name] = [len(rows), digest(rows)]
        finally:
            db.close()
    files = []
    for path in sorted((volume / "uploads").rglob("*")):
        require(not path.is_symlink(), "Unexpected upload link")
        if path.is_file():
            with path.open("rb") as stream:
                files.append((str(path.relative_to(volume)), hashlib.file_digest(stream, "sha256").hexdigest()))
    require(files, "Need a saved file")
    facts["uploads"] = [len(files), digest(files)]
    facts["credentials"] = [3, digest([(app.state / name).read_bytes().hex()
                                       for name in ("chat/key", "operator.hash", "search.key")])]
    return facts


def inspect(app, parked=False):
    current = app.containers()
    external = {r for r in compute.ROLES if compute.external(app.cfg, r)}
    expected = set(SERVICES) - external
    require(set(current) == expected and set(app.enabled) == set(SERVICES),
            "Test the complete seven-service application")
    if parked:
        require(not any(c["State"]["Running"] for c in current.values()), "Source installation should be stopped")
    else:
        require(report(app, True)["healthy"], "Application is not ready")
    applied = read_json(app.applied)
    release = hashlib.sha256((ROOT / "SOURCE.sha256").read_bytes()).hexdigest()
    require(release == applied["release"], "Use the installed candidate for this check")
    if "llama-cpp" in current:
        for key in ("TEXT_FILE", "PROJECTOR_FILE"):
            require("/models/" + app.env[key] in current["llama-cpp"]["Config"]["Cmd"], "Wrong model pair")
    for service, key in (("open-webui", "EMBEDDING_PATH"), ("llama-cpp", "TEXT_PATH")):
        if service in external:
            continue
        require(any(m["Source"] == app.env[key] and not m["RW"] for m in current[service]["Mounts"]),
                "Wrong weights mounted for " + service)
    ids = {s: c["Id"] for s, c in current.items()}
    require(all(applied["services"][s]["container"] == value for s, value in ids.items()), "Unexpected container")
    for role in external:
        if compute.remote(app.cfg, role):
            import remote
            ids[role] = "remote-" + remote.assignment(app, role, applied["services"][role])
            continue
        import workers
        from worker_client import paired_registry
        receipt = applied["services"]["comfyui"]
        row = receipt["external"]
        require(type(receipt["version"]) is int and receipt["version"] == 1
                and receipt["contract"] == workers.contract(app, "comfyui")
                and row["installation"] == app.cfg["id"]
                and row["device"] == compute.setting(app.cfg, "comfyui")["device"]
                and (parked or row == paired_registry(app.state)["active"]), "Unexpected Windows image worker")
        ids["comfyui"] = "win-" + row["run"]
    data = contents(app, parked)
    print(app.mode, "stopped" if parked else "online", "model", applied["model"], "release", release)
    print("Rows and files", {k: v[0] for k, v in data.items() if k != "credentials"})
    print("Service identities", {s: c[:12] for s, c in ids.items()})
    return {"boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "compute": compute.selected(app.cfg),
            "model": applied["modelRevision"], "embedding": applied["embeddingRevision"],
            "release": release, "volume": app.volume_name, "ids": ids, "data": data}


def exercise(mode, action):
    source = Project(mode).existing()
    target = lab.guard(source)
    checkpoint = source.state / "persistence-test.json"
    prior = None
    if action != "record":
        check_secret(checkpoint)
        prior = read_json(checkpoint)
        require(prior.get("lab") == target, "Stale lab checkpoint")
    restored = action == "restored"
    now = dict(inspect(source, parked=restored), lab=target)
    if prior:
        def compare_data(snapshot):
            for key in prior["data"]:
                require(prior["data"][key] == snapshot["data"][key], "Saved content changed in " + key)
            for field in ("release", "embedding"):
                require(prior[field] == snapshot[field], "Changed " + field)

        compare_data(now)
        require(prior["volume"] == now["volume"], "Source volume changed")
        require((now["boot"] != prior["boot"]) == (action == "reboot"), "Unexpected boot identity")
        require((now["model"] != prior["model"]) == (action == "switch"), "Wrong model revision")
        changed = {s for s in SERVICES if prior["ids"][s] != now["ids"][s]}
        expected = {"switch": {"llama-cpp"}, "replace": {"llama-cpp", "comfyui", "open-webui"},
                    "text-processor": {"llama-cpp"}, "image-processor": {"comfyui"}}
        changed_roles = {role for role in compute.ROLES if prior["compute"][role] != now["compute"][role]}
        require(changed_roles == (expected[action] if action.endswith("-processor") else set()),
                "Unexpected processor or location change")
        require(changed == expected.get(action, set()), "Unexpected container replacements")
        if restored:
            restored_app = Project("restore").existing()
            lab.guard(restored_app)
            other = inspect(restored_app)
            require(all(item == compute.choice() for item in other["compute"].values()),
                    "Restore did not start on local CPU")
            compare_data(other)
            require(other["volume"] != now["volume"] and other["model"] == now["model"]
                    and not set(other["ids"].values()).intersection(now["ids"].values()),
                    "Wrong restore identity, model or volumes")
        print("Verified", action, "with unchanged data, credentials, embedding and reviewed release")
    if not restored:
        save(checkpoint, json.dumps(now) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=("dev", "deploy"))
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("action", choices=("record", "switch", "replace", "reboot", "restored",
                                           "text-processor", "image-processor"))
    args = parser.parse_args()
    exercise(args.mode, args.action)
