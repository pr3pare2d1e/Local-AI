"""Shared gateway protocol and read-only checks for outstanding GPU ownership."""
from http.client import HTTPException, HTTPSConnection
import json
import re
import socket
import subprocess
import time

import compute
from core import BASE, PORTS, Problem, check_secret, pairs, read_json, require

RUN = re.compile("[0-9a-f]{32}")
ERRORS = (Problem, OSError, ValueError, KeyError, TypeError, HTTPException, subprocess.SubprocessError)
IDENTITY = ("version", "installation", "mode", "role", "device", "contract")


def fresh(data):
    stamp = data.get("sampleMs")
    return type(stamp) is int and abs(time.time_ns() // 1_000_000 - stamp) <= 60_000


def validate_health(data, expected):
    require(isinstance(data, dict) and type(data.get("version")) is int
            and all(data.get(key) == expected[key] for key in IDENTITY)
            and data.get("processor") == "cuda"
            and isinstance(data.get("run"), str) and RUN.fullmatch(data["run"])
            and type(data.get("jobs")) is int and data["jobs"] >= 0
            and data.get("ready") is True and fresh(data),
            "Worker identity, compatibility or readiness check failed")
    return data["run"]


def safe_metrics(gpu):
    if not isinstance(gpu, dict):
        return None
    result = {}
    for key in ("name", "driver"):
        value = gpu.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9 ._()+-]{1,80}", value):
            return None
        result[key] = value
    for key in ("usedMiB", "freeMiB", "totalMiB", "temperature", "utilization"):
        value = gpu.get(key)
        limit = {"temperature": 140, "utilization": 100}.get(key, 1048576)
        result[key] = value if type(value) is int and 0 <= value <= limit else None
    return result


def paired_registry(state):
    """A stopped paired worker still owns its card until its signed release."""
    root = state / "windows"
    path = root / "ownership.json"
    require(not root.is_symlink() and not path.is_symlink(), "Unexpected Windows ownership path")
    if not path.exists():
        marker = root / "enrolled"
        require(not marker.exists() and not marker.is_symlink(), "Lost Windows GPU ownership record")
        return {"active": None, "released": []}
    check_secret(path)
    record = read_json(path)
    require(isinstance(record, dict) and set(record) == {"active", "released"}
            and isinstance(record["released"], list)
            and all(isinstance(i, str) and RUN.fullmatch(i) for i in record["released"]),
            "Invalid Windows reservation")
    row = record["active"]
    if row is not None:
        require(isinstance(row, dict) and set(row) == {"installation", "device", "run"}
                and all(isinstance(v, str) for v in row.values()) and RUN.fullmatch(row["run"])
                and row["run"] not in record["released"] and compute.UUID.fullmatch(row["device"])
                and re.fullmatch("[a-f0-9]{24}", row["installation"]), "Invalid Windows assignment")
    return record


def paired_reservations():
    for mode in PORTS:
        row = paired_registry(BASE / mode)["active"]
        if row:
            yield row


def check_reservations(devices, other_profiles):
    native = {row["device"] for row in compute.reconciled().values()}
    require(devices.isdisjoint(other_profiles) and devices.isdisjoint(native)
            and not list(paired_reservations()), "Conflicting worker or device reservation")


def request(ctx, address, name, port, path, generation, ident, method, raw, *,
            source=None, contract=None, timeout=4):
    """Connect only to the pinned address. TLS authenticates the separate peer name."""
    if raw:
        require(method == "GET" and generation and ident and path.startswith("/view?"), "Invalid retrieval")
    headers = {"Connection": "close"}
    if contract is not None:
        headers["X-LocalAI-Contract"] = contract
    if generation is not None:
        require(isinstance(generation, str) and RUN.fullmatch(generation), "Invalid worker run")
        headers["X-LocalAI-Run"] = generation
    if ident is not None:
        require(generation, "Request identity without a worker run")
        headers["X-LocalAI-Request"] = ident
    conn = HTTPSConnection(name, port, context=ctx, timeout=timeout)
    try:
        with socket.create_connection((address, port), timeout=timeout, source_address=source) as sock:
            conn.sock = ctx.wrap_socket(sock, server_hostname=name)
            conn.request(method, path, headers=headers)
            response = conn.getresponse()
            limit = 16 * 1024 * 1024 if raw else 16384
            body = response.read(limit + 1)
            require(response.status == 200 and len(body) <= limit, "Private worker unavailable")
            if raw:
                require(body.startswith(b"\x89PNG\r\n\x1a\n"), "Unexpected worker image format")
                return body
            reply = json.loads(body, object_pairs_hook=pairs)
            require(isinstance(reply, dict), "Malformed gateway response")
            return reply
    finally:
        conn.close()
