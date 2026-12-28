"""Deployment identity and guest-only control primitives. Never evaluate a .env file."""

from __future__ import annotations

import base64
import datetime as dt
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager

import assets
import source

ROOT = source.ROOT
BASE = Path("/var/lib/localai")
SERVICES = ("traefik", "llama-cpp", "comfyui", "searxng", "open-webui", "backend", "frontend")
BUILT = {"open-webui", "comfyui", "frontend", "backend"}
ASSETS = {"llama-cpp": "text", "comfyui": "image", "open-webui": "embedding"}
PORTS = {"dev": 18081, "deploy": 18080, "restore": 18082}
LOOPBACK = "127.0.0.1"
ENV = {
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/root",
    "LANG": "C.UTF-8",
    "DOCKER_HOST": "unix:///var/run/docker.sock",
    "COMPOSE_PARALLEL_LIMIT": "1",
    "COMPOSE_DISABLE_ENV_FILE": "1",
    "COMPOSE_ANSI": "never",
}


class Problem(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def require(test, message):
    if not test:
        raise Problem(message)


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def run(*args, timeout=45, stdin=None, log=None, optional=False, diagnostics=False):
    """No shell, inherited credentials or user-selected Docker contexts."""
    p = subprocess.run(
        [str(item) for item in args],
        env=ENV,
        cwd="/",
        text=True,
        input=stdin if stdin is not None else "",
        timeout=timeout,
        stdout=log or subprocess.PIPE,
        stderr=subprocess.STDOUT if log or diagnostics else subprocess.PIPE,
    )
    if p.returncode != 0:
        if optional:
            return None
        detail = " See the private operation log." if log else ""
        raise Problem(
            f"{Path(args[0]).name} {args[1] if len(args) > 1 else ''} failed ({p.returncode}).{detail}"
        )
    return (p.stdout or "").strip()


def save(path, content, mode=0o600, gid=None):
    """Prepare the complete file beside its destination before publishing by rename."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content.encode())
        file.flush()
        os.fsync(file.fileno())
        os.fchmod(file.fileno(), mode)
        if gid is not None:
            os.fchown(file.fileno(), 0, gid)
    os.replace(file.name, path)
    # Power loss between the two writes of a switch must not lose its journal.
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def pairs(items):
    data = {}
    for key, value in items:
        if key in data:
            raise Problem("Duplicate configuration key")
        data[key] = value
    return data


def read_json(path):
    return json.loads(path.read_bytes(), object_pairs_hook=pairs)


def check_secret(path, group=False):
    require(
        path.exists() and path.is_file() and not path.is_symlink(),
        f"Missing {path.name}. Restore from backup.",
    )
    st = path.stat()
    require(
        st.st_uid == 0 and st.st_size > 0 and st.st_mode & (0o027 if group else 0o077) == 0,
        f"Unexpected permissions or empty {path.name}",
    )


def passwords(path, require_chat, require_operator):
    values = {}
    if path is not None:
        path = Path(path)
        require(
            path.is_absolute() and path.resolve().is_relative_to(Path("/run")),
            "Supply the root-only credential file under /run",
        )
        check_secret(path)
        values = read_json(path)
        require(
            isinstance(values, dict) and set(values) <= {"chat", "operator"}, "Invalid credentials format"
        )
    for key, required in [("chat", require_chat), ("operator", require_operator)]:
        if not required:
            continue
        if not path:
            require(os.isatty(0), "A terminal or --credential-file is required for first setup")
            values[key] = getpass.getpass(f"New {key} password: ")
            require(values[key] == getpass.getpass("Repeat password: "), "Passwords differ")
        pw = values.get(key)
        require(
            isinstance(pw, str) and len(pw) >= 14 and len(pw.encode()) <= 64 and pw.isprintable(),
            f"Use a printable {key} password of at least 14 characters and at most 64 bytes",
        )
    require(
        not (require_chat and require_operator) or values["chat"] != values["operator"],
        "Choose different passwords for chat and operations",
    )
    return values


def password_hash(password):
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    return "scrypt:32768:8:1:" + ":".join(base64.b64encode(x).decode() for x in (salt, derived)) + "\n"


def targets(items, enabled):
    require(items, "Specify one or more enabled services or all")
    if items == ["all"]:
        return list(enabled)
    require(
        len(set(items)) == len(items) and set(items) <= set(enabled),
        "Invalid, duplicate or disabled service. Choose " + ", ".join(enabled),
    )
    return [name for name in enabled if name in items]


def selected(items, mode):
    if items is None or items == ["all"]:
        return list(SERVICES)
    names = targets(items, SERVICES)
    require(mode == "dev" or set(names) == set(SERVICES), "Partial installs require --mode dev")
    if "traefik" not in names:
        names.insert(0, "traefik")
    require("open-webui" not in names or "llama-cpp" in names, "Open WebUI needs llama-cpp")
    require("frontend" not in names or "backend" in names, "Frontend needs the operations API")
    return names


def validate_binding(config):
    require(type(config["port"]) is int and 1024 <= config["port"] <= 65535, "Invalid guest port")
    browser = config["browser"]
    require(type(browser) is int and (browser == 80 or 1024 <= browser <= 65535), "Invalid browser port")
    if config["ip"] == LOOPBACK:
        require(browser == config["port"], "Local browser and service ports must match")
    else:
        import legacy_vbox
        require(config["ip"] == legacy_vbox.NAT, "Unsafe bind address")


def validate(config, mode):
    import compute

    keys = {"mode", "project", "id", "source", "ip", "port", "browser", "services"}
    require(
        isinstance(config, dict) and keys <= set(config) <= keys | {"model", "compute"} and mode in PORTS,
        "Invalid installation manifest",
    )
    require(config.get("model", "text") in ("text", "alternative"), "Unexpected model pair")
    require(config["mode"] == mode and config["project"] == "localai-" + mode, "Foreign project")
    require(isinstance(config["id"], str) and re.fullmatch("[a-f0-9]{24}", config["id"]),
            "Invalid installation identity")
    require(
        isinstance(config["source"], str) and re.fullmatch(r"/[A-Za-z0-9_./-]+", config["source"])
        and ".." not in Path(config["source"]).parts,
        "Use an absolute Linux source path without spaces or special characters",
    )
    validate_binding(config)
    require(
        isinstance(config["services"], list) and selected(config["services"], mode) == config["services"],
        "Invalid enabled services",
    )
    compute.validate(config)
    return config


def environment(cfg):
    import compute

    mode, ident, project = cfg["mode"], cfg["id"], cfg["project"]
    state = BASE / mode
    suffix = "" if cfg["browser"] == 80 else ":" + str(cfg["browser"])
    names = cfg["services"]
    variant = cfg.get("model", "text")
    files = list(assets.SPECS[variant]["files"])
    env = {
        "INSTALL_ID": ident,
        "PROJECT": project,
        "STATE": str(state),
        "SOURCE": cfg["source"],
        "RELEASE": str(state / "release"),
        "SOCKET_DIR": "/run/" + project,
        "BIND_IP": cfg["ip"],
        "HTTP_PORT": str(cfg["port"]),
        "BROWSER_PORT": str(cfg["browser"]),
        "WEBUI_VOLUME": project + "-webui-" + ident,
        "CHAT_ORIGIN": "http://ai.localhost" + suffix,
        "PLATFORM_ORIGIN": "http://platform.localhost" + suffix,
        "TEXT_PATH": str(assets.model_path(variant)),
        "IMAGE_PATH": str(assets.model_path("image")),
        "EMBEDDING_PATH": str(assets.model_path("embedding")),
        "TEXT_FILE": next(n for n in files if not n.startswith("mmproj")),
        "PROJECTOR_FILE": next(n for n in files if n.startswith("mmproj")),
        "SEARCH_ENABLED": str("searxng" in names).lower(),
        "IMAGES_ENABLED": str("comfyui" in names).lower(),
    }
    # A pre-upgrade CPU installation must still match its original compose.env byte for byte.
    for name, item in compute.selected(cfg).items():
        if item["device"] and not compute.external(cfg, name):
            env[compute.VARIABLE[name]] = item["device"]
    return env


def dotenv(values):
    for value in values.values():
        require(re.fullmatch(r"[A-Za-z0-9./:_-]+", value), "Unsafe generated environment value")
    return "".join(f"{k}={v}\n" for k, v in sorted(values.items()))


def docker_ready(wait=False):
    state = run(
        "systemctl", "show", "docker.service", "--property=ActiveState", "--value", optional=True, timeout=10
    )
    if state == "activating" and wait:
        print("Waiting up to five minutes for Docker to finish booting", flush=True)
        wait_for(
            lambda: run("systemctl", "is-active", "docker.service", optional=True, timeout=10) == "active",
            300,
            "Docker Engine",
        )
    elif state == "activating":
        raise Problem("Docker is still starting. Retry after systemctl is-active docker returns active.", 3)
    elif state != "active":
        raise Problem("Docker is unavailable. Check systemctl status docker on this guest.", 3)


def check_host(cfg):
    validate_binding(cfg)
    for cmd in ["docker", "curl", "bash", "openssl", "ip", "systemctl", "age"]:
        require(shutil.which(cmd, path=ENV["PATH"]), f"Missing Linux command {cmd}")
    run("docker", "compose", "version")
    run("docker", "info", "--format", "{{.ServerVersion}}")
    if cfg["ip"] != LOOPBACK:
        import legacy_vbox
        legacy_vbox.check_host(cfg)


def check_port(cfg):
    validate_binding(cfg)
    with socket.socket() as sock:
        try:
            sock.bind((cfg["ip"], cfg["port"]))
        except OSError as exc:
            raise Problem("Gateway address unavailable or port already in use") from exc


@contextmanager
def locked(mode, shared=False):
    BASE.mkdir(exist_ok=True, mode=0o700)
    path = BASE / f"localai-{mode}.lock"
    file = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(file, fcntl.LOCK_NB | (fcntl.LOCK_SH if shared else fcntl.LOCK_EX))
        except BlockingIOError as exc:
            raise Problem("Another operation is running", 75) from exc
        yield
    finally:
        os.close(file)


def snapshot(root, dest, expected=None):
    """Copy inventory regular files only. Privileged jobs never execute a live source mount."""
    require(root == ROOT, "Unexpected source root")
    files = list(source.entries())
    manifest = "".join(f"{source.digest(data)}  {name}\n" for name, data, _ in files)
    revision = source.digest(manifest.encode())
    require(
        expected is None or expected == revision,
        "Working copy changed during preparation. Retry the operation.",
    )
    dest.mkdir(parents=True, exist_ok=True)
    for name, data, mode in files:
        target = dest / name
        target.parent.mkdir(exist_ok=True, parents=True)
        save(target, data.decode(), mode)
    save(dest / "SOURCE.sha256", manifest, 0o644)
    return revision


def render_routes(services, browsers):
    definitions = read_json(ROOT / "docker/traefik/routes.json")
    routers, backends = {}, {}
    for service in services:
        if service == "traefik":
            continue
        entry, rule, url = definitions[service]
        if entry == "browser" and not browsers:
            continue
        router = {"entryPoints": [entry], "rule": rule, "service": service}
        if service == "backend":
            router["middlewares"] = ["strip-api"]
        routers[service] = router
        backends[service] = {
            "loadBalancer": {
                "servers": [{"url": url}],
                "passHostHeader": True,
                "responseForwarding": {"flushInterval": "-1ms"},
            }
        }
    return {
        "http": {
            "routers": routers,
            "services": backends,
            "middlewares": {"strip-api": {"stripPrefix": {"prefixes": ["/api"]}}},
        }
    }


def wait_for(predicate, seconds, label):
    end = time.monotonic() + seconds
    while True:
        if predicate():
            return
        if time.monotonic() >= end:
            raise Problem("Readiness timed out for " + label, 3)
        time.sleep(3)
