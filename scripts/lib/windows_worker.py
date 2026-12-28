"""Pinned external ComfyUI. No control channel to the Windows machine."""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
import tempfile

import compute
import job_gate
import worker_client
import workers
from core import check_secret, pairs, require, run, save, utc

ROLE = "comfyui"
INBOX = Path("/var/lib/localai-image-relay")


def save_registry(project, record):
    root = project.state / "windows"
    save(root / "ownership.json", json.dumps(record))
    if not (root / "enrolled").exists():
        save(root / "enrolled", "paired\n")


def bridge(project):
    # Resolve from the installation's real image network, never from an API parameter.
    network = project.name + "_images"
    info, = json.loads(run("docker", "network", "inspect", network, timeout=5))
    address = ipaddress.IPv4Address(info["IPAM"]["Config"][0]["Gateway"])
    require(info["Driver"] == "bridge" and info["Internal"]
            and info["Labels"].get("com.docker.compose.project") == project.name
            and address.is_private and not address.is_loopback, "Check image network")
    return str(address)


def route(project, config):
    workers.route(config, ROLE)
    http = config["http"]
    http["services"][ROLE]["loadBalancer"]["servers"] = [{"url": "https://" + bridge(project) + ":22432"}]
    tls = http["serversTransports"]["worker-comfyui"]
    base = "/etc/traefik/dynamic/clients/windows-images"
    tls["rootCAs"] = [base + "/ca.crt"]
    tls["certificates"] = [{"certFile": base + "/client.crt", "keyFile": base + "/client.key"}]


def request(project, path="/localai/health", generation=None, ident=None, method="GET", *, raw=False):
    root = project.state / "routes/clients/windows-images"
    ctx = ssl.create_default_context(cafile=str(root / "ca.crt"))
    ctx.load_cert_chain(root / "client.crt", root / "client.key")
    return worker_client.request(ctx, bridge(project), "worker-comfyui", 22432, path, generation, ident,
                                 method, raw, timeout=5)


def validate_health(project, data):
    expected = dict(version=1, installation=project.cfg["id"], mode=project.mode, role=ROLE,
                    device=compute.setting(project.cfg, ROLE)["device"], contract=workers.contract(project, ROLE))
    worker_client.validate_health(data, expected)
    return {key: data[key] for key in ("installation", "device", "run")}


def preflight(project):
    health = request(project)
    row = validate_health(project, health)
    require(health["jobs"] == 0, "Windows worker busy")
    records = worker_client.paired_registry(project.state)
    require(row["run"] not in records["released"] and records["active"] in (None, row),
            "Verify the previous Windows shutdown before assigning a different worker")
    require(all(entry == row for entry in worker_client.paired_reservations()), "Another installation has the Windows worker")
    require(all(role != ROLE and native["device"] != row["device"]
                for role, native in compute.claims().items()), "GPU slot already reserved")
    return row


def claim(project, row):
    record = worker_client.paired_registry(project.state)
    require(record["active"] in (None, row) and row["run"] not in record["released"],
            "Unverified Windows assignment")
    record["active"] = row
    save_registry(project, record)


def assign(project, row):
    """Keep the claim even on a lost acknowledgement. Never replay a job."""
    claim(project, row)
    response = request(project, "/localai/assigned", row["run"], method="POST")
    require(response.get("run") == row["run"] and response.get("state") == "assigned",
            "Could not confirm Windows assignment")
    job_gate.assign(project, row["run"])


def drain(project):
    """Acknowledge idle state, including after an offline return to CPU. No Docker control."""
    row = worker_client.paired_registry(project.state)["active"]
    require(row and row["installation"] == project.cfg["id"], "No active Windows reservation")
    with job_gate.hold(project):
        if compute.external(project.cfg):
            require(job_gate.assignment(project) in (row["run"], "closed"), "Mismatched assignment")
            # A lost reply must leave admissions closed until the worker is reconciled.
            job_gate.assign(project, "closed")
        response = request(project, "/localai/drain", row["run"], method="POST")
        require(response.get("run") == row["run"] and response.get("state") == "draining",
                "Check the Windows connection before stopping")


def receipt(project):
    row = worker_client.paired_registry(project.state)["active"]
    require(row and row["run"] == job_gate.assignment(project), "Missing worker assignment")
    return {"revision": project.revision, "external": row, "version": 1, "contract": workers.contract(project, ROLE),
            "deployed": utc()}


def details(project):
    spec = compute.setting(project.cfg, ROLE)
    result = {**spec, "effective": None, "model": "SD-Turbo", "issue": "route_failed",
              "gpu": None, "activity": "unknown"}
    try:
        data = request(project)
        result["issue"] = "incompatible" if worker_client.fresh(data) else "stale"
        if data.get("ready") is False:
            result["issue"] = data.get("issue") if data.get("issue") in (
                "out_of_memory", "gpu_unavailable", "device_mismatch", "unexpected_processor") else "not_ready"
        row = validate_health(project, data)
        require(row == worker_client.paired_registry(project.state)["active"] and row["run"] == job_gate.assignment(project),
                "Windows run changed")
        activity = job_gate.activity(project)
        if activity == "unknown":
            result.update(issue="uncertain")
            return False, result
        result.update(effective="cuda", gpu=worker_client.safe_metrics(data.get("gpu")), issue=None,
                      activity="busy" if data["jobs"] or activity == "busy" else "idle")
        return True, result
    except worker_client.ERRORS:
        return False, result


def verified_stop(root, row, envelope):
    # The relay writes opaque bytes. Only the separately pinned launcher key can sign.
    message = json.loads(envelope, object_pairs_hook=pairs)
    payload = base64.b64decode(message["payload"], validate=True)
    signature = base64.b64decode(message["signature"], validate=True)
    record = json.loads(payload, object_pairs_hook=pairs)
    require(record == {**row, "version": 1, "role": ROLE, "mode": root.parent.name, "stopped": True}
            and record["stopped"] is True and type(record["version"]) is int,
            "Stop record does not name the active reservation")
    check_secret(root / "signer.pub")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "signature").write_bytes(signature)
        (path / "payload").write_bytes(payload)
        run("openssl", "dgst", "-sha256", "-verify", root / "signer.pub",
            "-signature", path / "signature", path / "payload", timeout=5)


def accept_stop(project):
    record = worker_client.paired_registry(project.state)
    row = record["active"]
    if not row:
        return False
    require(row["installation"] == project.cfg["id"], "Inconsistent Windows pairing")
    for path in INBOX.glob("release-*.json"):
        if not re.fullmatch(r"release-[0-9a-f]{64}\.json", path.name):
            continue
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Invalid release file")
                body = stream.read(8193)
            require(len(body) <= 8192 and path.name == "release-" + hashlib.sha256(body).hexdigest() + ".json",
                    "Invalid release receipt")
            verified_stop(project.state / "windows", row, body)
        except worker_client.ERRORS:
            continue
        with job_gate.hold(project):
            if compute.external(project.cfg):
                job_gate.assign(project, "closed")
            record["released"].append(row["run"])
            record["active"] = None
            save_registry(project, record)
        return True
    return False
