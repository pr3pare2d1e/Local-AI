"""Independent, single-role Compose projects on this Ubuntu installation.

Only the gateway and the main Traefik join the role's internal transit network.
The provider has no published ports and cannot reach any other network.
"""
import copy
import hashlib
import ipaddress
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import ssl
import tempfile

import assets
from compute import ROLES, remote, setting
from core import require, run, save

NGINX = "nginx@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8"
NETWORK = {"llama-cpp": "text", "comfyui": "images"}
PORT = {"llama-cpp": 8080, "comfyui": 8188}
RULES = {
    "llama-cpp": r'''"GET /v1/models" 1;
    "POST /v1/chat/completions" 1;
    "POST /v1/completions" 1;
    "GET /health" 1;
    "GET /slots" 1;''',
    "comfyui": r'''"~^GET /(?:api/)?(?:system_stats|queue|view|ws|history(?:/[a-zA-Z0-9_-]+)?|object_info(?:/[a-zA-Z0-9_-]+)?)$" 1;
    "~^POST /(?:api/)?(?:upload/image|prompt)$" 1;''',
}


def separate(cfg, role):
    return role in ROLES and setting(cfg, role)["location"] == "worker"


def project_name(project, role):
    require(role in ROLES, "Invalid worker role")
    return project.name + "-worker-" + role


def route(config, role):
    """One authenticated upstream. Never retry or pool different image workers."""
    http = config["http"]
    balance = http["services"][role]["loadBalancer"]
    host = "worker-" + role
    base = "/etc/traefik/dynamic/clients/" + role
    balance["servers"] = [{"url": f"https://{host}:8443"}]
    balance["serversTransport"] = host
    http.setdefault("serversTransports", {})[host] = {
        "serverName": host,
        "rootCAs": [base + "/ca.crt"],
        "certificates": [{"certFile": base + "/client.crt", "keyFile": base + "/client.key"}],
        "forwardingTimeouts": {"dialTimeout": "5s", "responseHeaderTimeout": "1800s", "idleConnTimeout": "5s"},
    }


def material(project, role):
    """Issue an installation- and role-specific pair. Discard the signing key."""
    root = project.state / "workers" / role
    server = root / "server"
    clients = project.state / "routes" / "clients"
    client = clients / role
    for folder in (root, server, clients, client):
        folder.mkdir(parents=True, exist_ok=True)
        require(not folder.is_symlink() and folder.stat().st_uid == 0, "Unexpected worker directory")
        if folder != root:
            os.chown(folder, 0, 65532)
            folder.chmod(0o750)

    identities = (("server", server, "worker-" + role), ("client", client, "gateway-" + project.cfg["id"]))
    files = [folder / name for folder, prefix in ((client, "client"), (server, "server"))
             for name in ("ca.crt", prefix + ".key", prefix + ".crt")]
    if any(file.exists() for file in files):
        require(all(p.is_file() and not p.is_symlink() and p.stat().st_uid == 0 and p.stat().st_gid == 65532
                    and p.stat().st_mode & 0o777 == 0o440 for p in files), "Incomplete or unsafe worker credentials")
        # Check the whole pair before an existing provider can be drained.
        require((client / "ca.crt").read_bytes() == (server / "ca.crt").read_bytes(),
                "Worker and gateway trust different issuers")
        for purpose, folder, name in identities:
            path = folder / (purpose + ".crt")
            run("openssl", "x509", "-checkend", "3600", "-noout", "-in", path)
            run("openssl", "verify", "-trusted", folder / "ca.crt", "-purpose", "ssl" + purpose,
                "-verify_hostname", name, path)
            require(run("openssl", "x509", "-in", path, "-pubkey", "-noout") ==
                    run("openssl", "pkey", "-in", folder / (purpose + ".key"), "-pubout"),
                    "Worker private key does not match its certificate")
        return

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-days", "1095", "-subj", "/CN=LocalAI-" + role,
            "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", work / "ca.key", "-out", work / "ca.crt")
        for purpose, dest, name in identities:
            run("openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-subj", "/CN=" + name, "-keyout", work / "key", "-out", work / "request")
            save(work / "extensions", "basicConstraints=critical,CA:FALSE\nextendedKeyUsage=" +
                 purpose + "Auth\nsubjectAltName=DNS:" + name + "\n")
            run("openssl", "x509", "-req", "-in", work / "request", "-CA", work / "ca.crt",
                "-CAkey", work / "ca.key", "-CAcreateserial", "-days", "730", "-extfile", work / "extensions",
                "-out", work / "signed")
            for src, target in (("ca.crt", "ca.crt"), ("key", purpose + ".key"), ("signed", purpose + ".crt")):
                save(dest / target, (work / src).read_text(), 0o440, 65532)


def contract(project, role):
    """Identify the exact model pair, inference API, and workflows expected on both sides."""
    spec = assets.SPECS[project.assets[role]]
    value = {"role": role, "model": spec["revision"], "files": spec["files"],
             "selection": setting(project.cfg, role)}
    if remote(project.cfg, role):
        # Keep unrelated UI or documentation releases out of the inference
        # contract. Never accept the other installation's gateway or role.
        common = ["gpu/Dockerfile", "gpu/gateway.py", "gpu/policy.py", "comfyui/requirements.lock",
                  "comfyui/torch.cuda.lock"]
        engine = (["gpu/text.py", "gpu/run-text.sh", "gpu/observe_text.c", "llama-cpp/cpu.conf"]
                  if role == "llama-cpp" else ["gpu/images.py", "gpu/observe_images.py"])
        value.update(installation=project.cfg["id"], mode=project.mode, worker={
            path: hashlib.sha256((project.release / "docker" / path).read_bytes()).hexdigest()
            for path in common + engine})
    if role == "llama-cpp":
        value.update(server="b13719", alias="local-assistant", context=8192,
                     capabilities=["stream", "vision", "tools"])
    else:
        workflows = project.release / "docker/comfyui/workflows"
        value.update(server="0.50.0", capabilities=["generate", "edit", "upload", "ws", "history", "view"],
                     workflows={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in workflows.glob("*.json")})
        require(value["workflows"], "Missing image workflows")
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def definition(project, role, source):
    require(separate(project.cfg, role), "Not an independent worker")
    root = project.state / "workers" / role
    worker = copy.deepcopy(source)
    for key in ("build", "env_file", "depends_on", "profiles", "container_name"):
        worker.pop(key, None)
    # Compose emits empty Swarm defaults. Only the explicit GPU reservation
    # belongs in the portable Docker definition.
    if "deploy" in worker:
        devices = worker["deploy"]["resources"]["reservations"]["devices"]
        worker["deploy"] = {"resources": {"reservations": {"devices": devices}}}
    require(not worker.get("ports") and not worker.get("privileged") and not worker.get("network_mode")
            and "docker.sock" not in json.dumps(worker), "Invalid provider isolation")
    worker["networks"] = {"private": {}}
    worker["read_only"] = True
    worker["labels"]["io.localai.contract"] = contract(project, role)
    worker["restart"] = "no" if setting(project.cfg, role)["device"] else "unless-stopped"
    # These workers handle temporary request content. Do not collect Docker log streams.
    worker["logging"] = {"driver": "none"}
    if role == "comfyui":
        # Isolate transient inputs and results from the local worker and other modes.
        worker["volumes"] = [m for m in worker["volumes"] if m["target"] != "/work"]
        worker.setdefault("environment", {})["HOME"] = "/work/user"
        worker["tmpfs"] = [f"/work/{part}:uid=10001,gid=10001,mode=0700,size=128m"
                           for part in ("input", "output", "temp", "user")]
        worker["tmpfs"].append("/tmp:uid=10001,gid=10001,mode=0700,size=128m")
    gateway = {
        "image": NGINX, "entrypoint": ["nginx", "-c", "/run/worker.conf", "-g", "daemon off;"],
        "user": "65532:65532", "restart": "unless-stopped", "read_only": True,
        "tmpfs": ["/tmp:mode=1777,size=80m"], "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges=true"], "logging": {"driver": "none"},
        "labels": {"io.localai.install": project.cfg["id"], "io.localai.gateway": role},
        "volumes": [str(root / "server") + ":/run/tls:ro", str(root / "nginx.conf") + ":/run/worker.conf:ro"],
        "networks": {"private": {}, "transit": {"aliases": ["worker-" + role]}},
    }
    return {"name": project_name(project, role), "services": {role: worker, "ingress": gateway},
            "networks": {"private": {"internal": True},
                         "transit": {"external": True, "name": project.name + "_" + NETWORK[role]}}}


def unused_subnet(identity, routes):
    """A /28 per independent worker avoids exhausting Docker's default address pools."""
    used = [ipaddress.ip_network(r["dst"], strict=False) for r in routes
            if r.get("dst") and r["dst"] not in ("default", "0.0.0.0/0")]
    start = int(hashlib.sha256(identity.encode()).hexdigest()[:4], 16)
    pool = ipaddress.ip_network("10.224.0.0/12")
    if not any(pool.subnet_of(other) for other in used):
        for offset in range(65536):
            subnet = ipaddress.ip_network((pool.network_address + 16 * ((start + offset) % 65536), 28))
            if not any(other.overlaps(subnet) for other in used):
                return str(subnet)
    return None  # Use Docker's normal allocation if the host already routes this range.


def private_network(project, role):
    name = project_name(project, role)
    existing = run("docker", "network", "inspect", name + "_private", optional=True)
    if existing:
        info = json.loads(existing)[0]
        require(info["Internal"] and info["Labels"].get("com.docker.compose.project") == name,
                "Unexpected private worker network")
        network = ipaddress.ip_network(info["IPAM"]["Config"][0]["Subnet"])
        if network.prefixlen == 28 and network.subnet_of(ipaddress.ip_network("10.224.0.0/12")):
            return str(network)
        return None
    return unused_subnet(project.cfg["id"] + role, json.loads(run("ip", "-4", "-j", "route", "show", "table", "all")))


def compose(project, role, *args, timeout=180, log=False):
    root = project.state / "workers" / role
    command = ("docker", "compose", "--project-name", project_name(project, role),
               "-f", root / "compose.json", *args)
    if log:
        with (project.state / "operation.log").open("a") as out:
            return run(*command, timeout=timeout, log=out)
    return run(*command, timeout=timeout)


def stage(project, role, preview=False):
    material(project, role)
    root = project.state / "workers" / role
    template = (project.release / "docker/worker/nginx.conf.in").read_text()
    config = template.replace("@RULES@", RULES[role]).replace("@PROVIDER@", role + ":" + str(PORT[role]))
    spec = definition(project, role, project.definition[role])
    subnet = private_network(project, role)
    if subnet:
        spec["networks"]["private"]["ipam"] = {"config": [{"subnet": subnet}]}
    if preview:
        run("docker", "compose", "-f", "-", "config", "--quiet", stdin=json.dumps(spec))
        return
    save(root / "nginx.conf", config, 0o440, 65532)
    save(root / "compose.json", json.dumps(spec, indent=2) + "\n")
    compose(project, role, "config", "--quiet")


def connected(project, role):
    """Test the private ingress with the same CA, SNI and client identity as Traefik."""
    ingress = inspect(project, role).get("ingress", {})
    network = project.name + "_" + NETWORK[role]
    address = ingress.get("NetworkSettings", {}).get("Networks", {}).get(network, {}).get("IPAddress")
    if not address:
        return False
    client = project.state / "routes" / "clients" / role
    ctx = ssl.create_default_context(cafile=str(client / "ca.crt"))
    ctx.load_cert_chain(client / "client.crt", client / "client.key")
    name = "worker-" + role
    conn = HTTPSConnection(name, 8443, context=ctx, timeout=4)
    try:
        with socket.create_connection((address, 8443), timeout=4) as raw:
            conn.sock = ctx.wrap_socket(raw, server_hostname=name)
            conn.request("GET", "/v1/models" if role == "llama-cpp" else "/api/system_stats")
            reply = conn.getresponse()
            return reply.status == 200 and (role == "comfyui" or b"local-assistant" in reply.read(65536))
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


def inspect(project, role):
    """Reject any foreign or duplicate container before controlling a worker."""
    label = "com.docker.compose.project=" + project_name(project, role)
    ids = run("docker", "ps", "-aq", "--filter", "label=" + label).split()
    result = {}
    if ids:
        for info in json.loads(run("docker", "inspect", *ids)):
            labels = info["Config"]["Labels"]
            name = labels.get("com.docker.compose.service")
            require(labels.get("io.localai.install") == project.cfg["id"] and name in (role, "ingress")
                    and name not in result and (name != "ingress" or labels.get("io.localai.gateway") == role),
                    "Unexpected container in worker project")
            result[name] = info
    return result
