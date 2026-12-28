"""Exercise a real, disposable restore. Refuses the dev and deployment projects."""
import argparse
import hashlib
import os
from pathlib import Path
import sqlite3
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import Problem, SERVICES, locked, read_json, require, run, wait_for
from project import Project, WEBUI_SCHEMA
from probes import probe, report


def expect_failure(action, expected):
    try:
        action()
    except Problem as e:
        require(expected in str(e), "Failure stopped at the wrong precondition")
    else:
        raise Problem("A deliberately invalid state passed a release check")


def verify_closed(p):
    wait_for(lambda: all(probe(p.cfg["ip"], p.cfg["port"], "/", host, 404)
                         for host in ("platform.localhost", "ai.localhost")), 30, "closed browser routes")


def rehearse():
    p = Project("restore").existing()
    lab.guard(p)
    require(p.mode == "restore" and p.name == "localai-restore", "Wrong target")
    origin = read_json(p.state / "backup-release.json")
    require(origin["mode"] in ("dev", "deploy"), "Only a separately restored backup may be tested")
    require(set(p.enabled) == set(SERVICES) and report(p, True)["healthy"], "Start from a healthy copy")
    p.validate_owner()
    original = p.containers()
    require(all(original[s]["Id"] != origin["services"][s]["container"] for s in p.enabled),
            "Unexpected overlap with source")
    active = read_json(p.applied)
    import source
    source.verify()
    digest = hashlib.sha256((source.ROOT / "SOURCE.sha256").read_bytes()).hexdigest()
    require(active["release"] == digest, "Use the same candidate as the running restore")
    p.stage()
    require(all(p.image_id(s) == original[s]["Image"] for s in p.enabled), "Prepared images changed")
    # The original secret stays on the same local filesystem, and never enters any logs.
    secret = p.state / "chat/key"
    held = p.state / "rehearsal-key"
    require(not held.exists(), "Another rehearsal needs recovery")
    secret.rename(held)
    try:
        expect_failure(p.verify_state, "Missing key")
    finally:
        held.rename(secret)
    p.verify_state()
    print("Missing credential refused, original restored", flush=True)
    # Exercise both the nonexistent-volume and incorrect-label checks without
    # renaming, removing or mounting any other volume.
    wrong = Project("restore").existing()
    wrong.volume_name += "-unavailable"
    expect_failure(wrong.verify_state, "volume missing")
    wrong.volume_name = p.volume_name
    wrong.cfg["id"] = "0" * 24 if p.cfg["id"] != "0" * 24 else "1" * 24
    expect_failure(wrong.verify_state, "Wrong Open WebUI data volume")
    print("Missing and mismatched data volume refused", flush=True)
    run("docker", "stop", "--time", "40", original["searxng"]["Id"], timeout=70)
    try:
        installed = (p.release / "SOURCE.sha256").stat()
        expect_failure(lambda: p.rollout(["open-webui"]), "Recover searxng")
        unchanged = (p.release / "SOURCE.sha256").stat()
        require((installed.st_ino, installed.st_mtime_ns) == (unchanged.st_ino, unchanged.st_mtime_ns),
                "A failed preflight replaced the installed release")
        require(original["open-webui"]["Id"] == p.containers()["open-webui"]["Id"],
                "The unavailable dependency should have stopped deployment")
    finally:
        p.restart(["searxng"])
    print("Unavailable dependency stopped the rollout before a container change", flush=True)
    p.private_routes(False)
    verify_closed(p)
    p.compose("stop", "open-webui", timeout=150, log=True)
    file = p.volume() / "webui.db"
    copy = p.state / "rehearsal-known-good.db"
    require(not copy.exists(), "Quarantined database already present")
    # Keep a consistent backup before simulating an interrupted migration in the
    # isolated copy. No databases or directories under the source project are opened.
    with sqlite3.connect(f"file:{file}?mode=ro", uri=True) as db, sqlite3.connect(copy) as backup:
        db.backup(backup)
        require(backup.execute("PRAGMA quick_check").fetchone()[0] == "ok", "Invalid backup")
        require(backup.execute("SELECT version_num FROM alembic_version").fetchall() == [(WEBUI_SCHEMA,)],
                "Incompatible archive")
    try:
        with sqlite3.connect(file) as db:
            db.execute("UPDATE alembic_version SET version_num='interrupted_test_revision'")
        expect_failure(lambda: p.deploy(["open-webui"]), "Unexpected Open WebUI schema")
        verify_closed(p)
        require(not p.containers()["open-webui"]["State"]["Running"], "Schema failure started the application")
        print("Migration mismatch blocked rollout and kept both browser routes closed", flush=True)
    finally:
        require(not p.containers()["open-webui"]["State"]["Running"], "Stop the test writer before rollback")
        with sqlite3.connect(f"file:{copy}?mode=ro", uri=True) as good, sqlite3.connect(file) as dest:
            good.backup(dest)
        p.validate_owner()
    p.deploy(["open-webui"])
    require(report(p, True)["healthy"], "Recovery was incomplete")
    now = p.containers()
    require(now["open-webui"]["Image"] == original["open-webui"]["Image"], "Not the known-good image")
    require(all(now[s]["Id"] == original[s]["Id"] for s in p.enabled if s != "open-webui"),
            "An unrelated service changed")
    copy.unlink()
    print("Recovered using the same image, configuration and pre-migration database. Verify content in Chrome.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--disposable-restore", required=True, action="store_true")
    parser.parse_args()
    os.umask(0o077)
    require(os.geteuid() == 0, "Use sudo on the dedicated Linux guest")
    with locked("restore"):
        rehearse()
