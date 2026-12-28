"""Processor selection, physical device ownership and bounded GPU telemetry."""
import csv
import json
from pathlib import Path
import re
import shutil
import subprocess

from core import BASE, PORTS, Problem, check_secret, read_json, require, run, save

ROLES = ("llama-cpp", "comfyui")
SUFFIX = {"llama-cpp": "text", "comfyui": "images"}
VARIABLE = {"llama-cpp": "TEXT_GPU", "comfyui": "IMAGE_GPU"}
UUID = re.compile(r"GPU-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
CLAIMS = BASE / "gpu-claims.json"
FIELDS = "uuid,name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu"


def choice(processor="cpu", device=None, location="local"):
    return {"processor": processor, "device": device, "location": location}


def setting(cfg, role):
    return cfg.get("compute", {}).get(role, choice())


def validate(cfg):
    choices = cfg.get("compute", {})
    require(isinstance(choices, dict) and set(choices) <= set(ROLES).intersection(cfg["services"]),
            "Unknown or disabled inference role")
    seen = {}
    for role, item in choices.items():
        require(isinstance(item, dict) and set(item) == set(choice())
                and item["processor"] in ("cpu", "cuda") and item["location"] in ("local", "worker", "external", "remote"),
                "Invalid processor settings")
        if item["location"] == "external":
            require(role == "comfyui" and item["processor"] == "cuda" and cfg.get("ip") == "10.0.2.15",
                    "Only the VirtualBox image service may use the Windows worker")
        if remote(cfg, role):
            # The profile binds the card, model and network identity before routing.
            require(item["processor"] == "cuda", "A private worker must use CUDA")
        card = item["device"]
        if item["processor"] == "cpu":
            require(card is None, "CPU mode cannot reserve a GPU")
        else:
            require(isinstance(card, str) and UUID.fullmatch(card), "Specify one full physical GPU UUID")
            require(card not in seen or (seen[card] == "remote" and remote(cfg, role)),
                    "Chat and images require different GPUs")
            seen[card] = item["location"]


def selected(cfg):
    return {name: setting(cfg, name) for name in ROLES if name in cfg["services"]}


def external(cfg, role="comfyui"):
    return setting(cfg, role)["location"] in ("external", "remote")


def remote(cfg, role):
    return setting(cfg, role)["location"] == "remote"


def overlays(cfg):
    return [f"docker-compose.cuda-{SUFFIX[role]}.yml" for role, spec in selected(cfg).items()
            if spec["processor"] == "cuda" and not external(cfg, role)]


def check_definition(cfg, name, spec):
    """Validate the effective Compose merge, including defaults and overrides."""
    devices = spec.get("deploy", {}).get("resources", {}).get("reservations", {}).get("devices", [])
    require(not any(spec.get(key) for key in ("devices", "gpus", "runtime", "device_cgroup_rules")),
            "Unmanaged devices are forbidden")
    card = None if external(cfg, name) else setting(cfg, name)["device"]
    env = spec.get("environment", {})
    if not card:
        require(not devices and not env.get("NVIDIA_VISIBLE_DEVICES"), "Unexpected accelerator access")
        return
    require(len(devices) == 1 and devices[0].get("device_ids") == [card] and
            devices[0].get("driver") == "nvidia" and devices[0].get("capabilities") == ["gpu"]
            and devices[0].get("count") in (None, 0) and env.get("NVIDIA_VISIBLE_DEVICES") == card,
            "Expected one assigned NVIDIA GPU")
    require(spec.get("command") == ["--gpu-only"] if name == "comfyui" else
            text_arguments(spec.get("command", []), True),
            "CUDA arguments missing")


def text_arguments(command, cuda):
    flags = {"--n-gpu-layers": "0"} if not cuda else {
        "--device": "CUDA0", "--mmproj-device": "CUDA0", "--n-gpu-layers": "999",
        "--fit": "off", "--split-mode": "none"}
    return (isinstance(command, list) and
            all(command.count(k) == 1 and command[command.index(k)+1:command.index(k)+2] == [v]
                for k, v in flags.items()) and
            (not cuda or "--mmproj-offload" in command and "--no-mmproj-offload" not in command))


def claim(cfg, role):
    item = setting(cfg, role)
    return {"id": cfg["id"], "mode": cfg["mode"], "location": item["location"], "device": item["device"]}


def claims():
    require(not CLAIMS.is_symlink(), "Invalid GPU allocation file")
    if not CLAIMS.exists():
        return {}
    check_secret(CLAIMS)
    rows = read_json(CLAIMS)
    require(isinstance(rows, dict) and set(rows) <= set(ROLES), "Invalid GPU allocation file")
    seen = set()
    for row in rows.values():
        require(isinstance(row, dict) and set(row) == {"id", "mode", "location", "device"}
                and row["mode"] in ("deploy", "dev", "restore")
                and row["location"] in ("local", "worker") and isinstance(row["id"], str)
                and re.fullmatch("[0-9a-f]{24}", row["id"]) and isinstance(row["device"], str)
                and UUID.fullmatch(row["device"]) and row["device"] not in seen,
                "Inconsistent GPU allocation")
        seen.add(row["device"])
    return rows


def verify_claim(cfg, role):
    if external(cfg, role):
        return
    if setting(cfg, role)["device"]:
        require(claims().get(role) == claim(cfg, role), "GPU ownership mismatch. Check the processor journal.")


def reconciled():
    """A lost registry must not free the UUID of an offline or parked installation."""
    from core import validate as validate_manifest
    rows = claims()
    expected = {}
    for mode in PORTS:
        path = BASE / mode / "installation.json"
        if not path.exists():
            continue
        check_secret(path)
        cfg = validate_manifest(read_json(path), mode)
        for role, item in selected(cfg).items():
            if item["device"] and not external(cfg, role):
                require(role not in expected, "Duplicate GPU role in installation manifests")
                expected[role] = claim(cfg, role)
    require(rows == expected, "Cannot reconcile GPU reservations. Check each installation and its journal.")
    return rows


def allocation(rows, before, after, role, external_claims=()):
    """Pure transition. Never steal a slot, even if the old worker is unreachable."""
    updated = rows.copy()
    old, new = claim(before, role), claim(after, role)
    if old["device"] and not external(before, role):
        require(rows.get(role) == old, "Previous GPU assignment cannot be confirmed")
        del updated[role]
    if new["device"] and not external(after, role):
        for row in external_claims:
            require(role != "comfyui" and row["device"] != new["device"], "Windows GPU release pending")
        require(role not in updated, "Another installation owns the GPU slot for this role")
        require(all(other["device"] != new["device"] for other in updated.values()),
                "GPU already reserved by another role")
        updated[role] = new
    return updated


def store_claims(rows):
    save(CLAIMS, json.dumps(rows, indent=2) + "\n")


def audit_devices(cfg, rows):
    """Check managed containers as well as manifests. Offline containers count too."""
    prefix = cfg["project"].removesuffix(cfg["mode"])
    require(not run("docker", "ps", "-aq", "--filter", "label=io.localai.probe=" + prefix),
            "A device preflight container still exists. Confirm its shutdown first.")
    projects = {prefix + mode: (mode, "local", None) for mode in PORTS}
    projects.update({prefix + mode + "-worker-" + role: (mode, "worker", role)
                     for role in ROLES for mode in PORTS})
    ids = run("docker", "ps", "-aq", "--filter", "label=io.localai.install").split()
    found = set()
    for info in json.loads(run("docker", "inspect", *ids)) if ids else []:
        labels = info["Config"]["Labels"]
        project = labels.get("com.docker.compose.project")
        if project not in projects or runtime_matches(info, None):
            continue
        mode, location, worker = projects[project]
        role = labels.get("com.docker.compose.service")
        owner = rows.get(role)
        require(owner and role not in found and (worker is None or worker == role)
                and owner["id"] == labels["io.localai.install"] and owner["mode"] == mode
                and owner["location"] == location and runtime_matches(info, owner["device"]),
                "A managed GPU container does not match its reservation. Verify all installations.")
        found.add(role)


def smoke(cfg, role, image):
    """Run a networkless CUDA probe on an unclaimed card before closing a working CPU route."""
    card = setting(cfg, role)["device"]
    require(role in ROLES and isinstance(card, str) and UUID.fullmatch(card)
            and re.fullmatch("sha256:[a-f0-9]{64}", image), "Invalid GPU probe")
    args = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
            "--security-opt=no-new-privileges", "--cap-drop=ALL", "--tmpfs", "/tmp:size=128m",
            "--label", "io.localai.probe=" + cfg["project"].removesuffix(cfg["mode"]),
            "--gpus", "device=" + card, "--env", "NVIDIA_VISIBLE_DEVICES=" + card,
            "--env", "NVIDIA_DRIVER_CAPABILITIES=compute,utility"]
    visible = run(*args, "--entrypoint", "nvidia-smi", image, "--query-gpu=uuid", "--format=csv,noheader",
                  optional=True, timeout=90)
    require(visible == card, "Docker cannot isolate this card. Check NVIDIA Container Toolkit.")
    if role == "llama-cpp":
        result = run(*args, image, "--list-devices", timeout=90, diagnostics=True, optional=True) or ""
        require(re.search(r"\bCUDA0:", result) and not re.search(r"\bCUDA[1-9]\d*:", result),
                "CUDA llama.cpp could not initialize exactly one GPU")
    else:
        code = ("import torch; assert torch.version.cuda == '12.8' and torch.cuda.device_count() == 1; "
                "assert torch.ones(4,device='cuda:0').sum().item() == 4; print('cuda-ready')")
        result = run(*args, "--entrypoint", "python", image, "-c", code, timeout=120, optional=True)
        require(result == "cuda-ready", "CUDA PyTorch did not execute on the selected card")


def parse_cards(raw):
    result = {}
    for fields in csv.reader(raw.splitlines(), skipinitialspace=True):
        require(len(fields) == 8 and UUID.fullmatch(fields[0]) and fields[0] not in result,
                "Cannot identify physical NVIDIA devices")
        uid, name, driver, *metrics = fields
        require(len(name) <= 100 and name.isprintable() and re.fullmatch(r"[0-9.]+", driver),
                "Invalid GPU inventory")
        data = dict(zip(("totalMiB", "usedMiB", "freeMiB", "utilization", "temperature"),
                        [int(n) if re.fullmatch(r"\d{1,9}", n) else None for n in metrics]))
        result[uid] = {"name": name, "driver": driver, **data}
    return result


def inventory(container=None):
    prefix = ["docker", "exec", container] if container else []
    try:
        raw = run(*prefix, "nvidia-smi", "--query-gpu=" + FIELDS, "--format=csv,noheader,nounits",
                  optional=True, timeout=7)
    except (OSError, subprocess.TimeoutExpired):
        raw = None
    require(raw, "NVIDIA driver or GPU unavailable")
    return parse_cards(raw)


def minimum_memory(cfg, role):
    import assets
    variant = cfg.get("model", "text") if role == "llama-cpp" else "image"
    return (sum(size for size, _ in assets.SPECS[variant]["files"].values()) + 1048575) // 1048576


def check_space(role):
    """Reserve room for downloaded layers, the build snapshot and a second unpacked copy."""
    root = Path(run("docker", "info", "--format", "{{.DockerRootDir}}"))
    require(root.is_absolute() and root.is_dir(), "Cannot determine Docker storage capacity")
    # Docker Engine's containerd store may be on another filesystem.
    need = {"llama-cpp": 12, "comfyui": 40}[role]
    for path in (root, Path("/var/lib/containerd")):
        if path.is_dir():
            require(shutil.disk_usage(path).free >= need * 1024**3,
                    f"Allow {need} GiB free on {path} before preparing a new {role} CUDA image")


def preflight(cfg, role, current=None):
    item = setting(cfg, role)
    card = item["device"]
    if not card:
        return
    cards = inventory()
    require(card in cards, "Assigned card missing. List physical GPU UUIDs before switching.")
    # Even the compressed weights must fit. The real job also needs working memory.
    minimum = minimum_memory(cfg, role)
    active = current and current["State"]["Running"] and runtime_matches(current, card)
    available = cards[card]["freeMiB"] or 0
    if active:
        available += process_memory(current, card)
    require(available >= minimum, f"Insufficient free VRAM. Need at least {minimum} MiB.")
    runtimes = json.loads(run("docker", "info", "--format", "{{json .Runtimes}}"))
    require("nvidia" in runtimes, "Configure NVIDIA Container Toolkit for Docker first")


def runtime_matches(info, card):
    host = info["HostConfig"]
    requests = host.get("DeviceRequests") or []
    if host.get("Devices") or host.get("Privileged") or host.get("DeviceCgroupRules"):
        return False
    if card is None:
        return not requests
    return (len(requests) == 1 and requests[0].get("Driver") == "nvidia" and
            requests[0].get("Count", 0) == 0 and
            requests[0].get("DeviceIDs") == [card] and requests[0].get("Capabilities") == [["gpu"]])


def process_memory(info, card):
    """Match NVML's host PIDs to this container, excluding other users of the device."""
    cid = info["Id"]
    processes = run("docker", "top", cid, "-eo", "pid", timeout=5).splitlines()[1:]
    pids = {pid.strip() for pid in processes if pid.strip().isdigit()}
    usage = run("docker", "exec", cid, "nvidia-smi", "--query-compute-apps=gpu_uuid,pid,used_gpu_memory",
                "--format=csv,noheader,nounits", timeout=7)
    return sum(int(row[2]) for row in csv.reader(usage.splitlines(), skipinitialspace=True)
               if len(row) == 3 and row[0] == card and row[1] in pids and row[2].isdigit())


def details(cfg, role, info, ready, device_type=None):
    """Return only safe, typed fields. Dashboard probes never read a chat or queue payload."""
    item = setting(cfg, role)
    card = item["device"]
    model = ("SD-Turbo" if role == "comfyui" else
             "Qwen3.5 2B" if cfg.get("model") == "alternative" else "Qwen3.5 0.8B")
    result = {**item, "model": model, "effective": None, "issue": None, "gpu": None}
    if info and info["State"].get("OOMKilled"):
        result["issue"] = "out_of_memory"
    elif not info or not info["State"].get("Running"):
        result["issue"] = "stopped"
        if card:
            # A failed boot preflight leaves the container stopped without a
            # Docker error. Check its exact physical card on the host.
            try:
                verify_claim(cfg, role)
                device = inventory().get(card)
                result["gpu"] = device
                if not device or (info and re.search("nvidia|gpu|driver", info["State"].get("Error", ""), re.I)):
                    result["issue"] = "gpu_unavailable"
                elif device["freeMiB"] is not None and device["freeMiB"] < minimum_memory(cfg, role):
                    result["issue"] = "out_of_memory"
            except (Problem, OSError, ValueError, TypeError, subprocess.TimeoutExpired):
                result["issue"] = "gpu_unavailable"
    elif not runtime_matches(info, card):
        result["issue"] = "device_mismatch"
    elif card:
        try:
            verify_claim(cfg, role)
            cards = inventory(info["Id"])
            if list(cards) != [card]:
                result["issue"] = "device_mismatch"
            else:
                result["gpu"] = cards[card]
                if ready and role == "llama-cpp" and process_memory(info, card) == 0:
                    result["issue"] = "unexpected_processor"
                elif ((role == "comfyui" or not ready) and cards[card]["freeMiB"] is not None and
                      cards[card]["freeMiB"] + process_memory(info, card) < minimum_memory(cfg, role)):
                    result["issue"] = "out_of_memory"
        except (Problem, OSError, ValueError, TypeError, subprocess.TimeoutExpired):
            result["issue"] = "gpu_unavailable"
    if not result["issue"]:
        if not ready:
            result["issue"] = "not_ready"
        elif role == "comfyui" and device_type != item["processor"]:
            result["issue"] = "unexpected_processor"
        elif role == "llama-cpp":
            cmd = info["Config"].get("Cmd") or []
            if not text_arguments(cmd, bool(card)):
                result["issue"] = "unexpected_processor"
        if not result["issue"]:
            result["effective"] = item["processor"]
    return result
