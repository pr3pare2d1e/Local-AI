"""Role-specific private worker profiles. No remote start, restart, shell or arbitrary URL from Operations."""

from copy import copy
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re
import secrets
import ssl
from uuid import UUID

import assets
import compute
import job_gate
import workers
import worker_client
from core import BASE, LOOPBACK, PORTS, Problem, check_secret, pairs, read_json, require, run, save, utc

PROFILE = "remote.json"
CREDS = ("ca.pem", "client.pem", "client.key")
GATEWAYS = {"llama-cpp": 8443, "comfyui": 8444}
TAILNET = IPv4Network("100.64.0.0/10")
RESERVED = tuple(map(IPv4Network, ("100.100.0.0/24", "100.100.100.0/24", "100.115.92.0/23",
                                 "100.101.102.103/32")))
NODE = re.compile(r"[A-Za-z0-9_-]{6,64}")


def address(value):
    require(isinstance(value, str), "Expected a Tailscale IPv4 address")
    ip = IPv4Address(value)
    require(ip in TAILNET and all(ip not in net for net in RESERVED), "Invalid worker network address")
    return value


def validate(data):
    """Validate the portable schema before looking at credentials or contacting a peer."""
    require(isinstance(data, dict) and set(data) == {"version", "guest", "guest_id", "roles"}
            and type(data["version"]) is int and data["version"] == 2
            and isinstance(data["guest_id"], str) and NODE.fullmatch(data["guest_id"])
            and isinstance(data["roles"], dict) and set() < set(data["roles"]) <= set(GATEWAYS),
            "Invalid private worker profile")
    guest = address(data["guest"])
    peers, hosts, devices, names = {}, {}, {}, set()
    for role, dest in data["roles"].items():
        require(isinstance(dest, dict) and set(dest) ==
                {"host", "peer_id", "tls_name", "port", "device", "model_revision"}
                and type(dest["port"]) is int and dest["port"] == GATEWAYS[role]
                and all(isinstance(v, str) for k, v in dest.items() if k != "port")
                and compute.UUID.fullmatch(dest["device"]) and NODE.fullmatch(dest["peer_id"]),
                "Invalid role, gateway port, node or GPU UUID")
        name, host, peer = dest["tls_name"], address(dest["host"]), dest["peer_id"]
        require(1 < len(name) <= 63 and "." in name and not name.endswith(".localhost")
                and name[-1].isalpha() and name not in names
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", s) for s in name.split(".")),
                "Use a separate lower-case certificate name for each worker")
        names.add(name)
        require(host != guest and peer != data["guest_id"] and peers.setdefault(peer, host) == host
                and hosts.setdefault(host, peer) == peer and devices.setdefault(dest["device"], peer) == peer,
                "Inconsistent worker or physical device identity")
        models = ("text", "alternative") if role == "llama-cpp" else ("image",)
        require(dest["model_revision"] in {assets.SPECS[k]["revision"] for k in models},
                "Unexpected model revision for this worker role")
    return data


def check_network(dest):
    """Never trust a matching IP on a LAN, another tunnel or a reassigned node."""
    if "peer_id" not in dest:
        import legacy_vbox
        return legacy_vbox.check_network(dest)
    status = json.loads(run("tailscale", "status", "--json", timeout=4), object_pairs_hook=pairs)
    require(isinstance(status, dict) and status.get("BackendState") == "Running"
            and isinstance(status.get("Self"), dict) and isinstance(status.get("Peer"), dict),
            "Private network unavailable")
    local = status["Self"]
    require(local.get("ID") == dest["guest_id"] and not local.get("Expired")
            and isinstance(local.get("TailscaleIPs"), list) and dest["guest"] in local["TailscaleIPs"],
            "Unexpected application network identity")
    peers = [row for row in status["Peer"].values() if isinstance(row, dict)
             and isinstance(row.get("TailscaleIPs"), list) and dest["host"] in row["TailscaleIPs"]]
    require(len(peers) == 1 and peers[0].get("ID") == dest["peer_id"] and not peers[0].get("Expired"),
            "Unexpected private worker identity")
    routes = json.loads(run("ip", "-j", "-4", "route", "get", dest["host"], timeout=4))
    require(isinstance(routes, list) and len(routes) == 1 and isinstance(routes[0], dict)
            and routes[0].get("dev") == "tailscale0" and routes[0].get("prefsrc") == dest["guest"]
            and routes[0].get("dst") == dest["host"] and not routes[0].get("gateway"),
            "Unexpected private worker route")


def destinations(settings, clients):
    validate(settings)
    require(isinstance(clients, dict) and clients.keys() == settings["roles"].keys()
            and all(isinstance(v, str) and worker_client.RUN.fullmatch(v) for v in clients.values())
            and len(set(clients.values())) == len(clients), "Invalid role credentials")
    return {role: dict(item, guest=settings["guest"], guest_id=settings["guest_id"], client=clients[role])
            for role, item in settings["roles"].items()}


def profile(state, cfg):
    path = state / PROFILE
    check_secret(path)
    item = read_json(path)
    require(isinstance(item, dict) and item.get("installation") == cfg["id"], "Foreign endpoint profile")
    if cfg["ip"] != LOOPBACK:
        import legacy_vbox
        return legacy_vbox.destinations(item, cfg)
    require(set(item) == {"installation", "clients", "settings"}, "Invalid worker record")
    result = destinations(item["settings"], item["clients"])
    require(set(result) <= set(cfg["services"]), "Worker role not enabled")
    for role in compute.ROLES:
        if compute.remote(cfg, role):
            require(role in result and result[role]["device"] == compute.setting(cfg, role)["device"],
                    "Missing or mismatched worker reservation")
    return result


def destination(project, role):
    choices = profile(project.state, project.cfg)
    require(role in choices, "No prepared destination for this role")
    dest = choices[role]
    require(dest["model_revision"] == assets.SPECS[project.assets[role]]["revision"],
            "Reconfigure the worker for the current model pair")
    return dest


def endpoints(roles):
    return {(key, dest[key], dest["port"]) for dest in roles.values()
            for key in ("peer_id", "host") if key in dest}


def check_registration(state):
    path = state / PROFILE
    require(not path.is_symlink(), "Unexpected profile link")
    if not path.exists():
        require(not any((state / "routes/clients").glob("remote-*")),
                "Check orphaned worker credentials before assigning a device")


def reserved(exclude=None, preparing=None):
    # A stopped or disconnected installation still owns all its configured devices.
    cards, peers = set(), endpoints(preparing or {})
    for mode in PORTS:
        state = BASE / mode
        if state == exclude:
            continue
        path, manifest = state / PROFILE, state / "installation.json"
        require(not state.is_symlink() and not path.is_symlink() and not manifest.is_symlink(),
                "Unexpected worker reservation path")
        check_registration(state)
        if not (path.exists() or manifest.exists()):
            continue
        check_secret(manifest)
        cfg = read_json(manifest)
        require(cfg["mode"] == mode, "Foreign GPU reservation")
        if path.exists() or any(compute.remote(cfg, r) for r in compute.ROLES):
            require(path.exists(), "Lost private worker reservation")
            roles = profile(state, cfg)
            devices = {d["device"] for d in roles.values()}
            sockets = endpoints(roles)
            require(cards.isdisjoint(devices) and peers.isdisjoint(sockets), "Conflicting worker ownership")
            cards.update(devices)
            peers.update(sockets)
    return cards


def client_path(project, dest):
    return project.state / "routes/clients" / ("remote-" + dest["client"])


def fingerprint(path):
    return sha256(b"".join((path / name).read_bytes() for name in CREDS)).hexdigest()[:32]


def validate_client(path):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cafile=str(path / "ca.pem"))
    ctx.load_cert_chain(path / "client.pem", path / "client.key")
    return ctx


def private_directory(folder):
    require(folder.is_absolute() and folder.resolve() == folder and folder.is_dir()
            and folder.stat().st_uid == 0 and not folder.stat().st_mode & 0o077,
            "Use a private root-owned profile directory")


def configure(project, path):
    """Import a complete profile. Verify every role before changing either route or any reservation."""
    require(project.cfg["ip"] == LOOPBACK, "Use the native loopback installation")
    private_directory(path.parent)
    check_secret(path)
    settings = validate(read_json(path))
    require(set(settings["roles"]) <= set(project.enabled), "Worker role is disabled")
    require(not any((BASE / mode / "processor-switch.json").exists() for mode in PORTS),
            "Recover outstanding processor changes first")
    clients, authorities = {}, set()
    for role, item in settings["roles"].items():
        require(item["model_revision"] == assets.SPECS[project.assets[role]]["revision"],
                "Wrong model revision for the installation")
        folder = path.parent / compute.SUFFIX[role]
        private_directory(folder)
        for name in CREDS:
            check_secret(folder / name)
        validate_client(folder)
        run("openssl", "verify", "-trusted", folder / "ca.pem", "-purpose", "sslclient",
            "-verify_hostname", "localai-ubuntu-" + compute.SUFFIX[role], folder / "client.pem")
        ca = run("openssl", "x509", "-in", folder / "ca.pem", "-noout", "-fingerprint", "-sha256")
        require(ca and ca not in authorities, "Use independent worker authorities")
        authorities.add(ca)
        clients[role] = fingerprint(folder)
    prepared = destinations(settings, clients)
    for dest in prepared.values():
        check_network(dest)
    worker_client.check_reservations({d["device"] for d in prepared.values()}, reserved(project.state, prepared))
    target = project.state / PROFILE
    check_registration(project.state)
    if target.exists() or any(compute.remote(project.cfg, r) for r in compute.ROLES):
        for role, old in profile(project.state, project.cfg).items():
            require(role in prepared and all(prepared[role][key] == old[key]
                                            for key in ("device", "peer_id", "guest_id")),
                    "Retire the old reservation before removing or moving a worker")
            if old != prepared[role]:
                require(not compute.remote(project.cfg, role),
                        "Select CPU before replacing this role's endpoint or credentials")
                if role == "comfyui":
                    require(not job_gate.busy(project), "Reconcile pending images before replacing trust")
    root = project.state / "routes/clients"
    for role, item in prepared.items():
        source, dest = path.parent / compute.SUFFIX[role], client_path(project, item)
        for folder in (root, dest):
            folder.mkdir(exist_ok=True)
            require(folder.resolve() == folder and folder.stat().st_uid == 0, "Unsafe client directory")
            os.chown(folder, 0, 65532)
            folder.chmod(0o750)
        for name in CREDS:
            save(dest / name, (source / name).read_bytes().decode("ascii"), 0o440, 65532)
        require(fingerprint(dest) == item["client"], "Client files changed during import")
        validate_client(dest)
    record = {"installation": project.cfg["id"], "clients": clients, "settings": settings}
    save(target, json.dumps(record))
    rotate(project)
    print("Profile prepared. Routes unchanged. Export each configured role before commissioning.")


def definition(project, role):
    data = destination(project, role)
    require(
        compute.setting(project.cfg, role) == compute.choice("cuda", data["device"], "remote"),
        "Endpoint device and role must match the prepared selection",
    )
    result = {
        "version": 1,
        "installation": project.cfg["id"],
        "mode": project.mode,
        "role": role,
        "device": data["device"],
        "contract": workers.contract(project, role),
        "files": assets.SPECS[project.assets[role]]["files"],
    }
    if role == "comfyui":
        result["workflows"] = {
            f.name: sha256(f.read_bytes()).hexdigest()
            for f in (project.release / "docker/comfyui/workflows").glob("*.json")
        }
    return result


def route(project, config, role):
    data = destination(project, role)
    workers.route(config, role)
    http = config["http"]
    tls = http["serversTransports"]["worker-" + role]
    base = "/etc/traefik/dynamic/clients/" + client_path(project, data).name
    tls.update(
        serverName=data["tls_name"],
        rootCAs=[base + "/ca.pem"],
        certificates=[{"certFile": base + "/client.pem", "keyFile": base + "/client.key"}],
    )
    http["services"][role]["loadBalancer"]["servers"] = [{"url": f"https://{data['host']}:{data['port']}"}]
    router = http["routers"][role]
    router["rule"] += " && !PathPrefix(`/localai/assigned`) && !PathPrefix(`/localai/drain`)"
    key = "contract-" + role
    router["middlewares"] = [key]
    http["middlewares"][key] = {
        "headers": {"customRequestHeaders": {"X-LocalAI-Contract": definition(project, role)["contract"]}}
    }


def request(project, role, path="/localai/health", generation=None, ident=None, method="GET", *, raw=False):
    data = destination(project, role)
    check_network(data)
    folder = client_path(project, data)
    require(folder.resolve() == folder and all(not (folder / f).is_symlink() for f in CREDS)
            and fingerprint(folder) == data["client"], "Worker client has changed")
    ctx = validate_client(folder)
    return worker_client.request(
        ctx, data["host"], data["tls_name"], data["port"], path, generation, ident, method, raw,
        source=(data["guest"].split("/")[0], 0), contract=definition(project, role)["contract"],
    )


def validate_health(project, role, data):
    return worker_client.validate_health(data, definition(project, role))


def proven(data, role):
    """Only a completed CUDA operation from this worker run proves GPU use."""
    proof = data.get("lastProof")
    kinds = ("chat", "vision") if role == "llama-cpp" else ("generate", "edit", "recolor", "darken")
    try:
        return (
            isinstance(proof, dict)
            and proof["run"] == data["run"]
            and proof["kind"] in kinds
            and str(UUID(proof["request"], version=4)) == proof["request"]
            and type(proof["operations"]) is int
            and proof["operations"] > 0
            and type(proof["atMs"]) is int
            and 0 < proof["atMs"] <= data["sampleMs"]
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def preflight(project, role):
    dest = destination(project, role)
    worker_client.check_reservations({dest["device"]}, reserved(project.state, {role: dest}))
    reply = request(project, role)
    if reply.get("draining") is True and reply.get("issue") == "not_ready" and reply.get("jobs") == 0:
        # This is only permission to request admission, never to publish a route.
        reply = {**reply, "ready": True}
    generation = validate_health(project, role, reply)
    if reply["jobs"]:
        raise Problem("Wait for active GPU work", 75)
    return generation


def activate(project, role):
    generation = preflight(project, role)
    result = request(project, role, "/localai/assigned", generation, method="POST")
    require(result.get("run") == generation and result.get("state") == "assigned", "Worker did not confirm")
    require(
        validate_health(project, role, request(project, role)) == generation,
        "Worker changed during activation",
    )
    if role == "comfyui":
        job_gate.assign(project, "remote")


def receipt(project, role):
    return {
        "revision": project.revision,
        "contract": definition(project, role)["contract"],
        "version": 1,
        "deployed": utc(),
    }


def assignment(project, role, record):
    """Verify a saved worker identity without requiring an online engine."""
    expected = definition(project, role)
    require(
        record["version"] == 1
        and record["contract"] == expected["contract"]
        and (role != "comfyui" or job_gate.assignment(project) == "remote"),
        "Mismatched private worker receipt",
    )
    dest = destination(project, role)
    pin = (dest["client"] + dest["url"] if "url" in dest else json.dumps(dest, sort_keys=True))
    return sha256((record["contract"] + pin).encode()).hexdigest()


def rotate(project):
    save(project.state / "selector.id", secrets.token_hex(32))


def selector(project, role):
    """Bind each confirmation to its role, release, applied state and private profile."""
    if role not in GATEWAYS or project.journal.exists():
        return None
    selected = compute.setting(project.cfg, role)
    if selected != compute.choice() and not compute.remote(project.cfg, role):
        return None
    if not (project.state / PROFILE).exists() or role not in project.enabled:
        return None
    try:
        destination(project, role)
    except worker_client.ERRORS:
        # A missing or damaged profile cannot authorize a new GPU selection.
        return None
    files = (project.manifest, project.applied, project.state / PROFILE, project.state / "selector.id")
    h = sha256(role.encode())
    for file in files:
        if file.exists():
            check_secret(file)
            h.update(sha256(file.read_bytes()).digest())
    return {"revision": h.hexdigest(), "destinations": ["cpu", "gpu"]}


def standby(project, role):
    """Observe a prepared destination without changing the CPU route or admission state."""
    try:
        profile_data = destination(project, role)
        preview = copy(project)
        setting = compute.choice("cuda", profile_data["device"], "remote")
        preview.adopt({**project.cfg, "compute": {**project.cfg.get("compute", {}), role: setting}})
        data = request(preview, role)
    except worker_client.ERRORS:
        return "offline"
    try:
        validate_health(preview, role, data)
        return "busy" if data["jobs"] else "ready"
    except worker_client.ERRORS:
        return "incompatible" if data.get("ready") is True else "offline"


def details(project, role):
    # A healthy gateway can precede the first inference after a cold start.
    # Report the configured processor but keep effective unset until proof arrives.
    result = {
        **compute.setting(project.cfg, role),
        "location": "external",
        "effective": None,
        "proven": False,
        "gpu": None,
        "activity": "unknown",
        "issue": "route_failed",
        "cache": "unavailable",
        "model": "SD-Turbo"
        if role == "comfyui"
        else ("Qwen3.5 2B" if project.cfg.get("model") == "alternative" else "Qwen3.5 0.8B"),
    }
    try:
        data = request(project, role)
        result["issue"] = "incompatible" if worker_client.fresh(data) else "stale"
        if data.get("ready") is False:
            result["issue"] = (
                data.get("issue")
                if data.get("issue")
                in ("out_of_memory", "gpu_unavailable", "device_mismatch", "unexpected_processor")
                else "not_ready"
            )
        validate_health(project, role, data)
        activity = job_gate.activity(project) if role == "comfyui" else "idle"
        if activity == "unknown":
            result["issue"] = "uncertain"
            return False, result
        proof = proven(data, role)
        result.update(
            gpu=worker_client.safe_metrics(data.get("gpu")),
            issue=None,
            cache="verified",
            effective="cuda" if proof else None,
            proven=proof,
            activity="busy" if data["jobs"] or activity == "busy" else "idle",
        )
        return True, result
    except worker_client.ERRORS:
        return False, result
