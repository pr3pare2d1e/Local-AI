"""One-time Windows pairing. Only CSRs and public certificates cross the boundary."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assets
import compute
import job_gate
import worker_client
import workers
from core import PORTS, Problem, locked, pairs, require, run, save
from project import Project


def issue(tmp, peer, local_name, peer_name, local_server):
    """Use separate ephemeral roots for the two directions of trust."""
    require(isinstance(peer, str) and len(peer) < 8192, "Invalid CSR")
    run("openssl", "req", "-verify", "-noout", stdin=peer)
    run("openssl", "req", "-new", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "730",
        "-subj", "/CN=LocalAI-" + local_name, "-keyout", tmp / "issuer", "-out", tmp / "ca.crt")
    run("openssl", "req", "-new", "-newkey", "rsa:3072", "-nodes", "-subj", "/CN=" + local_name,
        "-keyout", tmp / "key", "-out", tmp / "request")

    def sign(request, cn, server):
        purpose = "serverAuth" if server else "clientAuth"
        save(tmp / "usage", "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
             f"extendedKeyUsage={purpose}\nsubjectAltName=DNS:{cn}\n")
        return run("openssl", "x509", "-req", "-days", "365", "-CA", tmp / "ca.crt",
                   "-CAkey", tmp / "issuer", "-CAcreateserial", "-subj", "/CN=" + cn,
                   "-extfile", tmp / "usage", stdin=request) + "\n"

    ca = (tmp / "ca.crt").read_text()
    mine = {"ca.crt": ca, "key": (tmp / "key").read_text(),
            "cert": sign((tmp / "request").read_text(), local_name, local_server)}
    return mine, {"ca": ca, "cert": sign(peer, peer_name, not local_server)}


def provision(project, request):
    require(set(request) == {"gateway", "connector", "signer", "device", "version"}
            and request["version"] == 1 and compute.UUID.fullmatch(request["device"]), "Invalid pairing request")
    root = project.state / "windows"
    require(not root.exists(), "Already paired. Retire the prior pairing first.")
    cfg = project.cfg
    require("comfyui" in project.enabled and cfg["ip"] == "10.0.2.15", "Expected a VirtualBox image installation")
    role = "comfyui"
    selected = compute.choice("cuda", request["device"], "external")
    project.cfg = {**cfg, "compute": {**cfg.get("compute", {}), role: selected}}
    try:
        contract = workers.contract(project, role)
    finally:
        project.cfg = cfg
    workflows = project.release / "docker/comfyui/workflows"
    metadata = {"version": 1, "installation": cfg["id"], "mode": project.mode, "device": request["device"],
                "contract": contract, "model_sha256": assets.SPECS["image"]["files"]["sd_turbo.safetensors"][1],
                "workflows": {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in workflows.glob("*.json")}}
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        mine, peer = issue(Path(tmp), request["gateway"], "consumer-comfyui", "worker-comfyui", False)
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        relay, connector = issue(Path(tmp), request["connector"], "relay.localai.test", "connector.localai.test", True)
    run("openssl", "req", "-verify", "-noout", stdin=request["signer"])
    signer = run("openssl", "req", "-noout", "-pubkey", stdin=request["signer"])
    clients = project.state / "routes/clients"
    clients.mkdir(exist_ok=True)
    os.chown(clients, 0, 65532)
    clients.chmod(0o750)
    target = clients / "windows-images"
    target.mkdir()
    os.chown(target, 0, 65532)
    target.chmod(0o750)
    for name, content in (("ca.crt", mine["ca.crt"]), ("client.crt", mine["cert"]), ("client.key", mine["key"])):
        save(target / name, content, 0o440, 65532)
    root.mkdir(mode=0o700)
    (root / "relay").mkdir(mode=0o700)
    for name, content in (("ca.crt", relay["ca.crt"]), ("server.crt", relay["cert"]), ("server.key", relay["key"])):
        save(root / "relay" / name, content)
    save(root / "signer.pub", signer + "\n")
    save(root / "worker.json", json.dumps(metadata))
    return {"worker": metadata, "connector": connector, "gateway": peer}


def retire(project):
    """Remove trust from the live paths without deleting evidence or losing a claim."""
    require(not compute.external(project.cfg), "Select CPU before retiring the pairing")
    require(not Path("/etc/systemd/system/localai-image-relay.service").exists(),
            "Retire the relay before rotating certificates")
    root = project.state / "windows"
    client = project.state / "routes/clients/windows-images"
    require(root.is_dir() and not root.is_symlink() and client.is_dir() and not client.is_symlink(),
            "Check the pairing before retirement")
    with locked("processors"), job_gate.hold(project):
        require(worker_client.paired_registry(project.state)["active"] is None and not job_gate.assignment(project),
                "Confirm the Windows stop before retiring this pairing")
        archived = project.state / ("retired-windows-" + secrets.token_hex(8))
        archived.mkdir(mode=0o700)
        client.rename(archived / "client")
        try:
            root.rename(archived / "worker")
        except OSError:
            (archived / "client").rename(client)
            raise
    print("Retired the pairing. The archived keys are outside live trust and backups.")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--mode", choices=PORTS, default="deploy")
    parser.add_argument("--retire", action="store_true")
    args = parser.parse_args()
    require(os.geteuid() == 0, "Run in Ubuntu with sudo")
    body = b"" if args.retire else sys.stdin.buffer.read(32769)
    require(len(body) <= 32768, "Request too large")
    with locked(args.mode):
        app = Project(args.mode)
        app.existing()
        if args.retire:
            return retire(app)
        print(json.dumps(provision(app, json.loads(body, object_pairs_hook=pairs))))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (Problem, ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(str(exc) if isinstance(exc, Problem) else "Pairing failed. Verify the request and state.")
