"""Bounded direct and routed checks. Responses are discarded except for expected fields."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
import json

import compute
import job_gate
import remote
import worker_client
import workers
import windows_worker as windows
from core import SERVICES, Problem, pairs, read_json, utc

DIRECT = {
    "traefik": (8090, "/ping"),
    "open-webui": (8080, "/ready"),
    "llama-cpp": (8080, "/health"),
    "comfyui": (8188, "/api/system_stats"),
    "searxng": (8080, "/healthz"),
    "frontend": (8080, "/"),
    "backend": (3000, "/health/ready"),
}
ROUTES = {
    "open-webui": ("ai.localhost", "/ready"),
    "frontend": ("platform.localhost", "/"),
    "backend": ("platform.localhost", "/api/health/ready"),
    "llama-cpp": ("text.ai.test", "/v1/models"),
    "comfyui": ("images.ai.test", "/api/system_stats"),
    "searxng": ("search.ai.test", "/healthz"),
}


def probe(ip, port, path, host=None, expect=200, contains=None):
    if not ip:
        return False
    client = HTTPConnection(ip, port, timeout=4)
    try:
        client.request("GET", path, headers={"Host": host or ip, "Connection": "close"})
        response = client.getresponse()
        return response.status == expect and (contains is None or contains in response.read(65536))
    except (OSError, HTTPException):
        return False
    finally:
        client.close()


def address(container):
    for net in container.get("NetworkSettings", {}).get("Networks", {}).values():
        if net.get("IPAddress"):
            return net["IPAddress"]
    return None


def read_worker(container, port, path):
    ip = address(container)
    if not ip:
        return None
    client = HTTPConnection(ip, port, timeout=4)
    try:
        client.request("GET", path, headers={"Connection": "close"})
        response = client.getresponse()
        if response.status == 200:
            return json.loads(response.read(1024 * 1024))
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        client.close()
    return None


def compatible(project, name, container, stats):
    """Check mounted identities and provider capabilities without any generation request."""
    if workers.separate(project.cfg, name):
        if container["Config"]["Labels"].get("io.localai.contract") != workers.contract(project, name):
            return False
    text = name == "llama-cpp"
    folder = "/models" if text else "/opt/comfy/models/checkpoints"
    expected = project.env["TEXT_PATH" if text else "IMAGE_PATH"]
    if not any(
        mount["Destination"] == folder and mount["Source"] == expected and not mount["RW"]
        for mount in container["Mounts"]
    ):
        return False
    if text:
        props = read_worker(container, 8080, "/props")
        cmd = container["Config"].get("Cmd") or []
        return (
            isinstance(props, dict)
            and props.get("model_alias") == "local-assistant"
            and props.get("modalities", {}).get("vision") is True
            and props.get("model_path") == "/models/" + project.env["TEXT_FILE"]
            and "/models/" + project.env["PROJECTOR_FILE"] in cmd
            and props.get("build_info", "").startswith("b13719-")
            and props.get("total_slots") == 1
            and "--jinja" in cmd
        )
    system = stats.get("system", {})
    info = read_worker(container, 8188, "/api/object_info/CheckpointLoaderSimple")
    variant = "cu128" if compute.setting(project.cfg, name)["device"] else "cpu"
    return (
        system.get("comfyui_version") == "0.50.0"
        and system.get("pytorch_version") == "2.10.0+" + variant
        and isinstance(info, dict)
        and "sd_turbo.safetensors" in info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
    )


def inspect_ready(project, name, container):
    if compute.remote(project.cfg, name):
        return remote.details(project, name)
    if compute.external(project.cfg, name):
        return windows.details(project)
    running = bool(container.get("State", {}).get("Running") and address(container))
    device_type = stats = None
    if running and name == "comfyui":
        stats = read_worker(container, *DIRECT[name])
        devices = stats.get("devices") if isinstance(stats, dict) else None
        ready = bool(isinstance(devices, list) and len(devices) == 1 and isinstance(devices[0], dict))
        if ready:
            device_type = devices[0].get("type")
    else:
        ready = running and probe(address(container), *DIRECT[name])
    if name not in compute.ROLES:
        return ready, None
    details = compute.details(project.cfg, name, container, ready, device_type)
    if ready and not details["issue"]:
        try:
            valid = compatible(project, name, container, stats)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, Problem):
            valid = False
        if not valid:
            details.update(issue="incompatible", effective=None)
    return ready and not details["issue"], details


def direct_ready(project, name, containers=None):
    container = (project.containers() if containers is None else containers).get(name, {})
    return inspect_ready(project, name, container)[0]


def worker_route(project, ip, host, name="comfyui"):
    if not ip:
        return False
    client = HTTPConnection(ip, 8081, timeout=4)
    try:
        if compute.remote(project.cfg, name):
            remote.check_network(remote.destination(project, name))
        client.request("GET", "/localai/health", headers={"Host": host, "Connection": "close"})
        response = client.getresponse()
        body = response.read(16385)
        if response.status != 200 or len(body) > 16384:
            return False
        data = json.loads(body, object_pairs_hook=pairs)
        if not isinstance(data, dict):
            return False
        if compute.remote(project.cfg, name):
            remote.validate_health(project, name, data)
            return name != "comfyui" or job_gate.assignment(project) == "remote"
        row = windows.validate_health(project, data)
        return row == worker_client.paired_registry(project.state)["active"] and row["run"] == job_gate.assignment(project)
    except worker_client.ERRORS:
        return False
    finally:
        client.close()


def routed(project, name, gateway):
    public = (project.cfg["ip"], project.cfg["port"])
    if name == "traefik":
        return all(
            probe(*public, "/", host, 404)
            for host in ("unknown.invalid", "text.ai.test", "images.ai.test", "search.ai.test")
        )
    host, path = ROUTES[name]
    if host.endswith(".test"):
        if compute.external(project.cfg, name):
            return worker_route(project, address(gateway), host, name)
        return probe(
            address(gateway), 8081, path, host, contains=b"local-assistant" if name == "llama-cpp" else None
        )
    return probe(*public, path, host) and (
        name != "open-webui" or probe(*public, "/api/config", host, contains=b'"enable_signup":false')
    )


def routes_ok(project, names):
    containers = project.containers()
    return all(routed(project, name, containers.get("traefik", {})) for name in names)


def report(project, check=False):
    containers = project.containers()
    # An unreadable switch journal leaves both roles uncertain. Suppress
    # selection until recovery can establish which route was published.
    interrupted = None
    if project.journal.exists():
        try:
            interrupted = read_json(project.journal)["role"]
        except (Problem, KeyError, OSError, ValueError, TypeError):
            interrupted = "unknown"

    def state(name):
        container = containers.get(name, {})
        details = container.get("State", {})
        running = details.get("Running", False)
        ready, processing = inspect_ready(project, name, container)
        if processing and interrupted is None:
            options = remote.selector(project, name)
            if options:
                processing["selector"] = options
                if not compute.external(project.cfg, name):
                    processing["standby"] = remote.standby(project, name)
                if name == "comfyui":
                    processing["pending"] = job_gate.busy(project)
        if processing and interrupted in (name, "unknown"):
            processing.update(issue="switching", effective=None)
            ready = False
        external = compute.external(project.cfg, name)
        # Docker in this guest cannot report a remote process's lifecycle.
        # Its health response is the only evidence that the worker is running.
        if external:
            running = ready
        if name == "comfyui" and processing and not external:
            try:
                processing["releasePending"] = worker_client.paired_registry(project.state)["active"] is not None
            except worker_client.ERRORS:
                # A damaged reservation must never look released or hide CPU service health.
                processing["releasePending"] = True
        routed_check = check or workers.separate(project.cfg, name) or external
        route = bool(ready and routed(project, name, containers.get("traefik", {}))) if routed_check else None
        if ready and processing and route is False:
            processing["issue"] = "route_failed"
            processing["effective"] = None
        if external:
            status = "ready" if ready and route else "degraded"
        elif not container:
            status = "missing"
        elif not running:
            status = "stopped"
        elif details.get("Restarting"):
            status = "starting"
        else:
            status = "ready" if ready and route is not False else "degraded"
        return {
            "id": name,
            "state": status,
            "running": running,
            "ready": ready,
            "route": route,
            **({"compute": processing} if processing else {}),
            "since": details.get("StartedAt") if running else None,
        }

    with ThreadPoolExecutor(max_workers=7) as pool:
        items = list(pool.map(state, project.enabled))
    return {
        "checkedAt": utc(),
        "mode": project.mode,
        "complete": len(project.enabled) == len(SERVICES),
        "healthy": all(item["state"] == "ready" for item in items),
        "services": items,
        "urls": [
            project.env[key]
            for item, key in (("open-webui", "CHAT_ORIGIN"), ("frontend", "PLATFORM_ORIGIN"))
            if item in project.enabled
        ],
        "guestPort": project.cfg["port"],
    }


def display(data, as_json):
    if as_json:
        print(json.dumps(data, separators=(",", ":")))
    else:
        print(f"{data['mode']} at {data['checkedAt']}  guest port {data['guestPort']}")
        for item in data["services"]:
            label = {True: "route OK", False: "route failed", None: ""}[item["route"]]
            print(f"{item['id']:15} {item['state']:10} {label}")
            if "compute" in item:
                spec = item["compute"]
                print(
                    " " * 16,
                    spec["model"],
                    spec["location"],
                    "configured",
                    spec["processor"],
                    "active",
                    spec["effective"] or "unconfirmed",
                    spec["device"] or "",
                    spec["issue"] or "",
                )
        print(*data["urls"], sep="\n")
        if not data["complete"]:
            print("Partial installation. Full acceptance is unavailable.")
