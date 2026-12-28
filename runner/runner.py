"""Privileged Linux side of the bounded, newline-delimited recovery protocol."""

from __future__ import annotations

import datetime
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import sqlite3
import struct
import subprocess
import sys
import threading

SERVICES = {"open-webui", "llama-cpp", "comfyui", "searxng"}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
REVISION = re.compile(r"[0-9a-f]{64}")
READ = {"status": "status.sh", "check": "check.sh"}
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "HOME": "/root"}
OK = {"ok": True}
BUSY = {"ok": False, "error": "busy"}
FAILED = {"ok": False, "error": "operation_failed"}
DENIED = {"ok": False, "error": "denied"}


def unique(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("Duplicate request key")
    return out


def allowed(data):
    if not isinstance(data, dict) or not isinstance(data.get("op"), str):
        return False
    if data["op"] in ("ping", "status", "check"):
        return set(data) == {"op"}
    return (
        data["op"] == "restart"
        and set(data) == {"op", "service", "requestId"}
        and isinstance(data["service"], str)
        and data["service"] in SERVICES
        and isinstance(data["requestId"], str)
        and bool(UUID.fullmatch(data["requestId"]))
    )


def selection_allowed(data):
    return (
        isinstance(data, dict)
        and set(data) == {"op", "service", "destination", "revision", "requestId"}
        and all(isinstance(value, str) for value in data.values())
        and data["op"] == "select"
        and data["service"] in ("llama-cpp", "comfyui")
        and data["destination"] in ("cpu", "gpu")
        and bool(REVISION.fullmatch(data["revision"]))
        and bool(UUID.fullmatch(data["requestId"]))
    )


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def schema(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, op TEXT, service TEXT,"
        " started TEXT, finished TEXT, result TEXT)"
    )
    db.execute("CREATE TABLE IF NOT EXISTS selections (id TEXT PRIMARY KEY, destination TEXT, revision TEXT)")


def interrupt_terminals(db):
    # Only while holding the installation lock. A live terminal selection
    # holds it exclusively until its final audit entry is committed.
    db.execute(
        "UPDATE actions SET finished=?, result='interrupted' WHERE result='running' AND id LIKE 'terminal-%'",
        (now(),),
    )


def reconcile_terminals(db, root, mode):
    """Mark abandoned CLI actions only after their exclusive project lock is free."""
    if not db.execute("SELECT 1 FROM actions WHERE result='running' AND id LIKE 'terminal-%'").fetchone():
        return
    import fcntl

    with (root.parent / f"localai-{mode}.lock").open("rb") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        interrupt_terminals(db)


@contextmanager
def terminal_audit(root, role, destination, revision):
    """Called by the trusted CLI inside locked(mode), never by the selector child."""
    path = root / "audit" / "actions.db"
    key = "terminal-" + os.urandom(16).hex()
    with sqlite3.connect(path) as db:
        schema(db)
        interrupt_terminals(db)
        db.execute("INSERT INTO actions VALUES(?,?,?,?,NULL,'running')", (key, "select", role, now()))
        db.execute(
            "INSERT INTO selections VALUES(?,?,?)",
            (key, destination, revision if REVISION.fullmatch(revision) else None),
        )
    result = "interrupted"
    try:
        yield
        result = "ok"
    except Exception as exc:
        result = {75: "busy", 77: "denied"}.get(getattr(exc, "code", None), "operation_failed")
        raise
    finally:
        with sqlite3.connect(path) as db:
            db.execute("UPDATE actions SET finished=?, result=? WHERE id=?", (now(), result, key))


class Runner:
    def __init__(self, mode, root, selector=False):
        if mode not in ("dev", "deploy", "restore"):
            raise ValueError("Invalid installation")
        self.mode, self.root = mode, root
        self.selector = selector
        self.serial = threading.Lock()
        self.db = root / "audit" / "actions.db"
        with sqlite3.connect(self.db) as db:
            schema(db)
            # Each service owns its own requests. Restarting the recovery service
            # must never retire a selection still running in the other process.
            db.execute(
                "UPDATE actions SET finished=?, result='interrupted' "
                "WHERE result='running' AND id NOT LIKE 'terminal-%' AND (op='select')=?",
                (now(), int(selector)),
            )

    def execute(self, data):
        op = data["op"]
        if self.selector:
            name = "maintenance/processor.sh"
            args = ["select", data["service"], data["destination"], "--revision", data["revision"]]
        else:
            name = READ.get(op, "restart-images.sh")
            args = ["--json"] if op in READ else [data["service"]]
        command = [str(self.root / "release/scripts" / name), "--mode", self.mode, *args]
        try:
            result = subprocess.run(
                command,
                env=ENV,
                cwd=self.root / "release",
                timeout={"restart": 675, "select": 1800}.get(op, 50),
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdout=subprocess.PIPE if op in READ else subprocess.DEVNULL,
                check=False,
            )
            if result.returncode == 75:
                return BUSY
            if op in ("restart", "select") and result.returncode == 77:
                return DENIED
            if result.returncode == 0 or (op == "check" and result.returncode == 3):
                if op in READ and len(result.stdout) <= 32768:
                    return {"ok": True, "status": json.loads(result.stdout)}
                if op in ("restart", "select"):
                    return OK
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return FAILED

    def status(self):
        # processor.sh holds the project lock throughout a change. Reconnecting
        # browsers can still see the active operation without retrying a POST.
        with sqlite3.connect(self.db) as db:
            reconcile_terminals(db, self.root, self.mode)
            rows = db.execute(
                "SELECT op, service, started, finished, result, destination FROM actions a "
                "LEFT JOIN selections USING (id) ORDER BY a.rowid DESC LIMIT 25"
            ).fetchall()
        fields = ("op", "service", "started", "finished", "result")
        events = [dict(zip(fields, row), **({"destination": row[5]} if row[5] else {})) for row in rows]
        if any(e["op"] == "select" and e["result"] == "running" for e in events):
            result = {
                "ok": True,
                "status": {
                    "mode": self.mode,
                    "checkedAt": now(),
                    "services": [],
                    "healthy": False,
                    "complete": False,
                    "selecting": True,
                },
            }
        else:
            result = self.execute({"op": "status"})
        if result.get("ok"):
            result["status"]["events"] = events
        return result

    def dispatch(self, data):
        if not (selection_allowed(data) if self.selector else allowed(data)):
            return DENIED
        op = data["op"]
        if op == "ping":
            return OK
        if not self.serial.acquire(blocking=False):
            return BUSY
        try:
            if op == "status":
                return self.status()
            key = data.get("requestId", os.urandom(16).hex())
            with sqlite3.connect(self.db) as db:
                # The selector and recovery runner have independent process locks.
                # Reserve the audit row in one transaction before either runs a script.
                db.execute("BEGIN IMMEDIATE")
                reconcile_terminals(db, self.root, self.mode)
                previous = db.execute(
                    "SELECT op,service,destination,revision,result FROM actions "
                    "LEFT JOIN selections USING (id) WHERE id=?",
                    (key,),
                ).fetchone()
                if previous:
                    # A retry may read its recorded result only for the same
                    # operation, service, destination and confirmed revision.
                    if previous[:4] != (
                        op,
                        data.get("service"),
                        data.get("destination"),
                        data.get("revision"),
                    ):
                        return DENIED
                    return {"ok": OK, "denied": DENIED, "busy": BUSY, "running": BUSY}.get(
                        previous[4], FAILED
                    )
                if db.execute("SELECT 1 FROM actions WHERE result='running' LIMIT 1").fetchone():
                    return BUSY
                db.execute(
                    "INSERT INTO actions VALUES(?,?,?,?,NULL,'running')",
                    (key, op, data.get("service"), now()),
                )
                if self.selector:
                    db.execute(
                        "INSERT INTO selections VALUES(?,?,?)", (key, data["destination"], data["revision"])
                    )
            result = self.execute(data)
            label = "ok" if result.get("ok") else result["error"]
            if result.get("status", {}).get("healthy") is False:
                label = "degraded"
            with sqlite3.connect(self.db) as db:
                db.execute("UPDATE actions SET finished=?, result=? WHERE id=?", (now(), label, key))
            return result
        finally:
            self.serial.release()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        response = DENIED
        try:
            peer = self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            _, uid, _ = struct.unpack("3i", peer)
            if uid not in (0, 1000):
                return
            line = self.rfile.readline(1025)
            if len(line) <= 1024 and line.endswith(b"\n"):
                response = self.server.runner.dispatch(json.loads(line, object_pairs_hook=unique))
        except (OSError, ValueError, sqlite3.Error, RecursionError):
            response = FAILED
        try:
            self.wfile.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")
        except OSError:
            pass


def main(mode, selector=False):
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
        request_queue_size = 8

    root = Path("/var/lib/localai") / mode
    runner = Runner(mode, root, selector)
    folder = Path("/run") / ("localai-" + mode)
    os.chown(folder, 0, 27021)
    os.chmod(folder, 0o750)
    name = folder / ("selector.sock" if selector else "runner.sock")
    if name.is_socket():
        name.unlink()
    with Server(str(name), Handler) as server:
        server.runner = runner
        os.chown(name, 0, 27021)
        os.chmod(name, 0o660)
        server.serve_forever()


if __name__ == "__main__":
    if sys.argv[2:] not in ([], ["--selector"]):
        raise SystemExit("Unknown service")
    main(sys.argv[1], bool(sys.argv[2:]))
