"""Trusted Compose snapshot, lifecycle and data checks for a single installation."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import stat
import tempfile
import time

import assets
import compute
import workers
from core import (ASSETS, BASE, BUILT, LOOPBACK, PORTS, ROOT, SERVICES, Problem, check_host, check_port,
                  check_secret, dotenv, environment, password_hash, passwords, read_json,
                  render_routes, require, run, save, selected, snapshot, utc, validate, wait_for)


# The pinned v0.14.3 image contains 91 Alembic migrations with one head.
# Verify this value against the image's migration graph when upgrading WebUI.
WEBUI_SCHEMA = "a8c3e5f2d917"


def verify_schema(db):
    require(db.execute("SELECT version_num FROM alembic_version").fetchall() == [(WEBUI_SCHEMA,)],
            "Unexpected Open WebUI schema. Keep the browser closed and restore matching data and images.")


class Project:
    def __init__(self, mode):
        require(mode in PORTS, "Invalid mode")
        self.mode = mode
        self.state = BASE / mode
        self.manifest = self.state / "installation.json"
        self.release = self.state / "release"
        self.name = "localai-" + mode
        self.unit = self.name + "-runner.service"
        self.boot_unit = self.name + "-accelerators.service"
        self.applied = self.state / "applied.json"
        self.prepared = self.state / "prepared.json"
        self.env_file = self.state / "compose.env"
        self.journal = self.state / "processor-switch.json"

    def adopt(self, config):
        self.cfg = validate(config, self.mode)
        self.enabled = config["services"]
        self.env = environment(config)
        self.assets = {**ASSETS, "llama-cpp": config.get("model", "text")}
        self.volume_name = self.env["WEBUI_VOLUME"]

    def existing(self, check_data=True, modifying=True):
        require(self.manifest.exists(), "Installation not found. Run install.sh or restore its manifest.")
        check_secret(self.manifest)
        self.adopt(read_json(self.manifest))
        if modifying:
            require(not self.journal.exists(), "Interrupted processor switch. Use processor.sh recover.")
            require(str(ROOT) == self.cfg["source"] or ROOT == self.release, "Installation belongs to another checkout")
        if check_data:
            self.verify_state()
        return self

    def prepare_new(self, args):
        mode = self.mode
        port = PORTS[mode] if args.guest_port is None else args.guest_port
        config = {"mode": mode, "project": self.name, "id": secrets.token_hex(12),
                  "ip": LOOPBACK if args.binding is None else args.binding,
                  "source": str(ROOT), "port": port, "model": "alternative",
                  "browser": port if args.browser_port is None else args.browser_port,
                  "services": selected(args.services, mode)}
        self.adopt(config)
        require(not self.state.exists(), "Incomplete installation directory. Restore its manifest.")
        for resource in ["container", "network", "volume"]:
            matches = run("docker", resource, "ls", *(["-a"] if resource == "container" else []),
                          "-q", "--filter", f"label=com.docker.compose.project={self.name}")
            require(not matches, "Project name already in use. Check existing resources.")
        require(not run("docker", "volume", "ls", "-q", "--filter", f"name=^{self.name}-webui-"),
                "Found existing data without installation identity. Recover it first.")
        check_host(self.cfg)
        check_port(self.cfg)
        need_gib = 2 + sum({"llama-cpp": 3, "comfyui": 10, "open-webui": 10}.get(s, 1) for s in self.enabled)
        require(shutil.disk_usage("/var/lib").free >= need_gib * 1024**3, f"Allow {need_gib} GiB free to install")

    def preview(self, assume_yes, additions=None):
        enabled = self.enabled
        if additions:
            require(set(additions).isdisjoint(enabled), "Add only missing dev services")
            enabled = selected(enabled + additions, self.mode)
        print(f"Project {self.name} on {self.cfg['ip']}:{self.cfg['port']}")
        print("Enabled:", ", ".join(enabled))
        if "llama-cpp" in enabled:
            label = "2B" if self.assets["llama-cpp"] == "alternative" else "0.8B"
            print("Local text and vision model: Qwen3.5", label)
        if set(enabled) != set(SERVICES):
            print("Partial installation. Unavailable:", ", ".join(n for n in SERVICES if n not in enabled))
        if not assume_yes:
            require(os.isatty(0) and input("Continue [y/N]? ").lower() in ("y", "yes"), "Cancelled")

    def create(self, credential_file):
        creds = passwords(credential_file, "open-webui" in self.enabled, "backend" in self.enabled)
        self.state.mkdir(parents=True, mode=0o700)
        self.state.chmod(0o700)
        save(self.manifest, json.dumps(self.cfg, indent=2) + "\n")
        (self.state / "routes").mkdir(mode=0o755)
        (self.state / "routes").chmod(0o755)
        self.provision(self.enabled, creds)

    def expand(self, additions, credential_file):
        require(self.mode == "dev" and set(additions).isdisjoint(self.enabled), "Add only missing dev services")
        names = selected(self.enabled + additions, self.mode)
        required = 2 + sum({"llama-cpp": 3, "comfyui": 10, "open-webui": 10}.get(n, 1) for n in additions)
        require(shutil.disk_usage(self.state).free >= required * 1024**3, "Free more space before expanding")
        creds = passwords(credential_file, "open-webui" in additions, "backend" in additions)
        self.provision(additions, creds)
        self.adopt({**self.cfg, "services": names})
        save(self.manifest, json.dumps(self.cfg, indent=2) + "\n")
        save(self.state / "compose.env", dotenv(self.env))

    def provision(self, services, creds):
        if "open-webui" in services:
            private = self.state / "chat"
            private.mkdir()
            save(private / "key", secrets.token_urlsafe(48))
            save(private / "bootstrap", creds["chat"])
            run("docker", "volume", "create", "--label", "io.localai.install=" + self.cfg["id"],
                "--label", "io.localai.project=" + self.name, self.volume_name)
        if "backend" in services:
            require(not (self.state / "operator.hash").exists(), "Operator already configured")
            (self.state / "audit").mkdir(mode=0o700)
            save(self.state / "operator.hash", password_hash(creds["operator"]), 0o440, 27021)
        if "searxng" in services:
            (self.state / "search").mkdir()
            save(self.state / "search.key", secrets.token_hex(32))
        if "comfyui" in services:
            work = self.state / "comfy"
            work.mkdir()
            os.chown(work, 10001, 10001)
            for name in ("user", "input", "output", "temp"):
                (work / name).mkdir()
                os.chown(work / name, 10001, 10001)

    def volume(self):
        raw = run("docker", "volume", "inspect", self.volume_name, optional=True)
        require(raw, "Open WebUI volume missing. Restore it before starting.")
        ref = json.loads(raw)[0]
        labels = ref.get("Labels") or {}
        require(ref["Name"] == self.volume_name and ref["Driver"] == "local" and not ref.get("Options")
                and labels.get("io.localai.install") == self.cfg["id"]
                and labels.get("io.localai.project") == self.name, "Wrong Open WebUI data volume")
        return Path(ref["Mountpoint"])

    def verify_state(self, check_env=True):
        require(not self.state.is_symlink() and self.state.stat().st_uid == 0
                and stat.S_IMODE(self.state.stat().st_mode) == 0o700, "Unsafe state directory")
        if "open-webui" in self.enabled:
            check_secret(self.state / "chat/key")
            volume = self.volume()
            if (self.state / "owner.ready").exists():
                require((volume / "webui.db").is_file() and (volume / "webui.db").stat().st_size > 0,
                        "Owner database missing. Restore the data volume.")
                require((volume / ".installation").is_file()
                        and (volume / ".installation").read_text() == self.cfg["id"],
                        "Data identity mismatch. Restore the matching backup.")
            else:
                check_secret(self.state / "chat/bootstrap")
        if "searxng" in self.enabled:
            check_secret(self.state / "search.key")
        if "backend" in self.enabled:
            check_secret(self.state / "operator.hash", group=True)
        if self.applied.exists():
            check_secret(self.applied)
            check_secret(self.state / "compose.env")
            require(not check_env or (self.state / "compose.env").read_text() == dotenv(self.env),
                    "Installed environment changed. Restore it or perform an explicit release upgrade.")
        self.containers()

    def containers(self):
        ids = run("docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={self.name}").split()
        records = {}
        for info in json.loads(run("docker", "inspect", *ids)) if ids else []:
            labels = info["Config"]["Labels"]
            name = labels.get("com.docker.compose.service")
            require(labels.get("io.localai.install") == self.cfg["id"] and name in self.enabled
                    and name not in records, "Unexpected container for this project")
            if name == "open-webui":
                require(any(m.get("Name") == self.volume_name and m["Destination"] == "/app/backend/data"
                            for m in info["Mounts"]), "Unexpected Open WebUI volume binding")
            records[name] = info
        for role in self.enabled:
            if compute.external(self.cfg, role):
                require(role not in records and not workers.inspect(self, role),
                        "Conflicting guest provider for remote assignment")
            if workers.separate(self.cfg, role):
                remote = workers.inspect(self, role)
                if role in remote:
                    require(role not in records, "Duplicate local and independent providers")
                    records[role] = remote[role]
        return records

    def compose(self, *args, log=False, timeout=120):
        docker = self.release / "docker"
        override = "dev" if self.mode == "dev" else "deploy"
        command = ["docker", "compose", "--project-name", self.name, "--project-directory", docker,
                   "--env-file", self.env_file, "-f", docker / "docker-compose.yml",
                   "-f", docker / f"docker-compose.{override}.yml"]
        for overlay in compute.overlays(self.cfg):
            command.extend(["-f", docker / overlay])
        command.extend(args)
        if not log:
            return run(*command, timeout=timeout)
        with (self.state / "operation.log").open("a") as file:
            run(*command, log=file, timeout=timeout)

    def stage(self, build_only=False, expected=None):
        require(ROOT != self.release, "Run releases from the verified working copy")
        revision = snapshot(ROOT, self.release, expected)
        if build_only:
            self.env_file = self.release / ".build.env"
        save(self.env_file, dotenv(self.env))
        self.revision = revision
        if not build_only and "searxng" in self.enabled:
            template = (self.release / "docker/searxng/settings.yml.in").read_text()
            settings = template.replace("__SECRET__", (self.state / "search.key").read_text())
            save(self.state / "search/settings.yml", settings, 0o644)
        self.load_definition()

    def load_definition(self):
        self.definition = json.loads(self.compose("config", "--format", "json"))["services"]
        require(set(self.definition) == set(SERVICES), "Unexpected Compose service inventory")
        for name, spec in self.definition.items():
            require(not spec.get("privileged") and not spec.get("network_mode"), "Invalid isolation")
            if name == "traefik":
                ports = spec.get("ports", [])
                require(isinstance(ports, list) and len(ports) == 1 and isinstance(ports[0], dict)
                        and ports[0].get("host_ip") == self.cfg["ip"]
                        and ports[0].get("published") == str(self.cfg["port"])
                        and ports[0].get("target") == 8080 and ports[0].get("protocol") == "tcp",
                        "Gateway port differs from the installation")
            else:
                require(not spec.get("ports"), "Only Traefik may publish a port")
            require("docker.sock" not in json.dumps(spec), "Forbidden Docker socket mount")
            compute.check_definition(self.cfg, name, spec)
            if name not in BUILT:
                require("@sha256:" in spec["image"], "Unpinned image")

    @contextmanager
    def candidate(self, cfg=None):
        # Use a private staging directory. Rejected deploys and failed builds
        # must leave the runner's scripts and the backup manifest unchanged.
        with tempfile.TemporaryDirectory(dir=self.state, prefix=".build-") as tmp:
            candidate = Project(self.mode)
            candidate.adopt(cfg or self.cfg)
            candidate.release = Path(tmp)
            candidate.stage(build_only=True)
            yield candidate

    def rebuild(self, names):
        with self.candidate() as candidate:
            candidate.prepare(names)

    def rollout(self, names, install=False):
        with self.candidate() as candidate:
            if install:
                candidate.prepare(names, reuse=True)
            current, gate = candidate.preflight(names, install)
            self.stage(expected=candidate.revision)
        self.apply(names, current, gate, install)

    def build_digest(self, name):
        prefixes = {
            "open-webui": ("docker/open-webui/", "docker/comfyui/workflows/", "docker/.dockerignore"),
            "comfyui": ("docker/comfyui/",),
            "backend": ("backend/",),
            "frontend": ("frontend/",),
        }
        service = self.definition[name]
        if name not in prefixes:
            return service["image"]
        inputs = hashlib.sha256()
        inputs.update(service["build"].get("target", "").encode())
        ignored = None
        if name == "comfyui":
            inputs.update(self.variant(name).encode())
            other = "cpu" if compute.setting(self.cfg, name)["device"] else "cuda"
            ignored = f"docker/comfyui/torch.{other}.lock"
        for line in (self.release / "SOURCE.sha256").read_text().splitlines():
            path = line.split("  ", 1)[1]
            if path != ignored and path.startswith(prefixes[name]):
                inputs.update((line + "\n").encode())
        return inputs.hexdigest()

    def image_id(self, name):
        return run("docker", "image", "inspect", "--format", "{{.Id}}",
                   self.definition[name]["image"], optional=True)

    def variant(self, name):
        return name + ("-cuda" if compute.setting(self.cfg, name)["device"] else "")

    def retain(self, name, image, variant=None):
        # With the containerd image store, moving the only tag may make a
        # running image uninspectable. Keep bounded references for this project.
        require((name in BUILT or name == "llama-cpp") and name in self.enabled, "Unexpected local image")
        prefix = f"{self.name}-{variant or self.variant(name)}:"
        current = prefix + "current"
        old = run("docker", "image", "inspect", "--format", "{{.Id}}", current, optional=True)
        if old != image:
            if old:
                run("docker", "image", "tag", old, prefix + "previous")
            run("docker", "image", "tag", image, current)
            require(run("docker", "image", "inspect", "--format", "{{.Id}}", current) == image,
                    "Unable to retain the active image for " + name)

    def prepare(self, names, reuse=False):
        receipts = read_json(self.prepared) if self.prepared.exists() else {}
        current = self.containers()
        for name in names:
            require(not compute.external(self.cfg, name), "Manage the assigned image worker on Windows")
            print("Preparing", name, flush=True)
            if name in ASSETS:
                assets.prepare(self.assets[name], True)
            inputs = self.build_digest(name)
            image = self.image_id(name)
            if name in BUILT:
                receipt = receipts.get(self.variant(name), {})
                if not (reuse and image and receipt.get("image") == image and receipt.get("inputs") == inputs):
                    if compute.setting(self.cfg, name)["device"] and (not image or receipt.get("inputs") != inputs):
                        compute.check_space(name)
                    if name in current:
                        attached = current[name]["HostConfig"].get("DeviceRequests")
                        self.retain(name, current[name]["Image"], name + ("-cuda" if attached else ""))
                    self.compose("build", name, log=True, timeout=10800)
            elif not image:
                if compute.setting(self.cfg, name)["device"]:
                    compute.check_space(name)
                self.compose("pull", name, log=True, timeout=7200)
            image = self.image_id(name)
            require(image, "Missing prepared image for " + name)
            if name == "llama-cpp":
                run("docker", "image", "tag", image, self.name + "-" + self.variant(name) + ":prepared")
            if workers.separate(self.cfg, name):
                if not run("docker", "image", "inspect", workers.NGINX, optional=True):
                    run("docker", "pull", workers.NGINX, timeout=1800)
            receipts[self.variant(name)] = {"image": image, "inputs": inputs, "revision": self.revision}
            save(self.prepared, json.dumps(receipts, indent=2) + "\n")

    def private_routes(self, browsers, blocked=None):
        config = render_routes(self.enabled, browsers)
        for role in self.enabled:
            if role == blocked:
                del config["http"]["routers"][role]
            elif compute.remote(self.cfg, role):
                import remote
                remote.route(self, config, role)
            elif compute.external(self.cfg, role):
                from windows_worker import route
                route(self, config)
            elif workers.separate(self.cfg, role):
                workers.route(config, role)
        path = self.state / "routes/services.yml"
        if not path.exists() or path.read_text() != json.dumps(config):
            save(path, json.dumps(config), 0o644)

    def install_runner(self):
        units = Path("/etc/systemd/system")
        templates = {self.boot_unit: "localai-accelerators.service.in"}
        selector = self.name + "-selector.service"
        if "backend" in self.enabled:
            (self.state / "audit").mkdir(mode=0o700, exist_ok=True)
            # Pre-create the lock inode before systemd binds this file writable.
            fd = os.open(BASE / "localai-processors.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            templates[self.unit] = "localai-runner.service.in"
            templates[selector] = "localai-selector.service.in"
        reload_units = False
        for name, template in templates.items():
            text = (self.release / "runner" / template).read_text().replace("@MODE@", self.mode)
            path = units / name
            if not path.is_file() or path.read_text() != text:
                save(path, text, 0o644)
                reload_units = True
            if run("systemctl", "is-enabled", name, optional=True) != "enabled":
                run("systemctl", "enable", "--no-reload", name)
                reload_units = True
        # Unnecessary daemon reloads can revoke GPU access on some cgroup runtimes.
        if reload_units:
            run("systemctl", "daemon-reload")
        if "backend" not in self.enabled:
            return
        run("systemctl", "restart", self.unit)
        for unit, name in ((self.unit, "runner.sock"), (selector, "selector.sock")):
            wait_for(lambda: (Path(self.env["SOCKET_DIR"]) / name).is_socket() and
                     run("systemctl", "is-active", unit, optional=True) == "active", 15, name)

    def validate_owner(self):
        if "open-webui" not in self.enabled:
            return
        root = self.volume()
        with sqlite3.connect(f"file:{root}/webui.db?mode=ro", uri=True, timeout=10) as db:
            require(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "Open WebUI database check failed")
            verify_schema(db)
            users = db.execute('SELECT role, email FROM "user"').fetchall()
            require(len(users) == 1 and users[0][0] == "admin", "Expected exactly one owner")
        if not (self.state / "owner.ready").exists():
            require(users[0][1] == "owner@localai.test", "Unexpected initial owner")
            save(root / ".installation", self.cfg["id"])
            save(self.state / "owner.ready", self.cfg["id"])
            (self.state / "chat/bootstrap").unlink(missing_ok=True)

    def up(self, names, recreate=False):
        if "open-webui" in names:
            import job_gate
            job_gate.prepare(self)
        args = ["up", "-d", "--no-deps", "--no-build", "--pull", "never"]
        if recreate:
            args.append("--force-recreate")
        for name in names:
            if compute.external(self.cfg, name):
                continue
            if name in compute.ROLES:
                compute.verify_claim(self.cfg, name)
            if workers.separate(self.cfg, name):
                workers.stage(self, name)
                workers.compose(self, name, *args, name, "ingress", timeout=360, log=True)
            else:
                self.compose(*args, name, timeout=360, log=True)

    def record(self, names):
        containers = self.containers()
        applied = read_json(self.applied) if self.applied.exists() else {"services": {}}
        for name in names:
            if compute.remote(self.cfg, name):
                import remote
                applied["services"][name] = remote.receipt(self, name)
                continue
            if compute.external(self.cfg, name):
                from windows_worker import receipt
                applied["services"][name] = receipt(self)
                continue
            if name in BUILT or name == "llama-cpp":
                require(self.image_id(name) == containers[name]["Image"], "Image did not apply for " + name)
                self.retain(name, containers[name]["Image"])
            applied["services"][name] = {"revision": self.revision, "image": containers[name]["Image"],
                                         "buildInputs": self.build_digest(name),
                                         "container": containers[name]["Id"], "deployed": utc()}
        applied.update({"release": self.revision, "mode": self.mode, "browserPort": self.cfg["browser"],
                        "schema": WEBUI_SCHEMA if "open-webui" in self.enabled else None,
                        "guestPort": self.cfg["port"], "bind": self.cfg["ip"],
                        "chatOrigin": self.env["CHAT_ORIGIN"], "operationsOrigin": self.env["PLATFORM_ORIGIN"],
                        "modelRevision": assets.SPECS[self.assets["llama-cpp"]]["revision"],
                        "imageRevision": assets.SPECS["image"]["revision"],
                        "embeddingRevision": assets.SPECS["embedding"]["revision"],
                        "model": self.cfg.get("model", "text"),
                        "compute": compute.selected(self.cfg),
                        "workflows": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in (self.release / "docker/comfyui/workflows").glob("*.json")}})
        save(self.applied, json.dumps(applied, indent=2) + "\n")

    def wait_ready(self, name, seconds):
        """Fail early when the same container repeatedly exits during startup."""
        from probes import direct_ready
        initial = {}

        def ready():
            items = self.containers()
            item = items.get(name, {})
            if item:
                if compute.setting(self.cfg, name)["device"] and item["State"]["Status"] in ("dead", "exited"):
                    raise Problem(name + " exited on its assigned GPU. Check CUDA and available memory.", 3)
                count = item.get("RestartCount", 0)
                first = initial.setdefault(item["Id"], count)
                if count - first >= 3:
                    raise Problem(f"{name} repeatedly exited. Inspect guest logs for {item['Name'].lstrip('/')}.", 3)
            return direct_ready(self, name, items)

        wait_for(ready, seconds, name)

    def check_prepared(self, name):
        if compute.remote(self.cfg, name):
            import remote
            remote.preflight(self, name)
            return
        if compute.external(self.cfg, name):
            from windows_worker import preflight
            preflight(self)
            return
        if name in ASSETS:
            assets.prepare(self.assets[name], False)
        self.check_image(name)

    def check_image(self, name):
        if workers.separate(self.cfg, name):
            require(run("docker", "image", "inspect", workers.NGINX, optional=True),
                    "Prepare the private worker gateway first")
        image = self.image_id(name)
        require(image, f"Prepare the image for {self.variant(name)} first")
        if name in BUILT:
            receipts = read_json(self.prepared) if self.prepared.exists() else {}
            receipt = receipts.get(self.variant(name), {})
            require(receipt.get("image") == image and receipt.get("inputs") == self.build_digest(name),
                    f"Missing or stale build. Prepare {self.variant(name)} first")

    def preflight(self, names, install):
        from probes import direct_ready
        self.verify_state()
        check_host(self.cfg)
        current = self.containers()
        if not current.get("traefik", {}).get("State", {}).get("Running"):
            check_port(self.cfg)
        for name in names:
            self.check_prepared(name)
            if name in compute.ROLES:
                compute.verify_claim(self.cfg, name)
                if compute.setting(self.cfg, name)["device"]:
                    compute.preflight(self.cfg, name, current.get(name))
        gate = install or "open-webui" in names or "traefik" in names
        if gate and not install:
            # Keep the current browser and recovery console available when an
            # unselected dependency is already unavailable before a rollout.
            for other in self.enabled:
                if other not in names and not compute.external(self.cfg, other):
                    require(direct_ready(self, other, current),
                            f"Recover {other} before updating the browser services.")
        return current, gate

    def deploy(self, names, install=False):
        current, gate = self.preflight(names, install)
        self.apply(names, current, gate, install)

    def apply(self, names, current, gate, install):
        from probes import routes_ok
        if gate:
            self.private_routes(False)
            if "traefik" in current:
                time.sleep(3)
            if (self.state / "owner.ready").exists():
                self.validate_owner()
        if install:
            self.install_runner()
        for name in names:
            print("Starting", name, flush=True)
            changed = install and name in current and current[name]["Image"] != self.image_id(name)
            self.up([name], recreate=not install or changed)
            self.wait_ready(name, 600 if name in ASSETS else 180)
            if name == "open-webui":
                bootstrap = (self.state / "chat/bootstrap").exists()
                self.validate_owner()
                if bootstrap:
                    # Remove initial administrator credentials from the process as well as disk.
                    self.compose("restart", "--no-deps", name, timeout=120, log=True)
                    self.wait_ready(name, 600)
                    self.validate_owner()
        if gate:
            self.validate_owner()
            dependencies = [n for n in self.enabled if n in ("llama-cpp", "comfyui", "searxng")
                            and not compute.external(self.cfg, n)]
            wait_for(lambda: routes_ok(self, dependencies), 75, "private providers before browser release")
            self.private_routes(True)
        try:
            local = [n for n in (self.enabled if gate else names) if not compute.external(self.cfg, n)]
            wait_for(lambda: routes_ok(self, local), 75, "routed connections")
        except Problem:
            if gate:
                self.private_routes(False)
            raise
        self.record(names)

    def restart(self, names):
        require(not any(compute.external(self.cfg, name) for name in names),
                "Manage the assigned image worker on Windows")
        from probes import routes_ok
        current = self.containers()
        for name in names:
            require(name in current, f"Missing {name}. Run deploy-images.sh {name} first.")
            if name in compute.ROLES:
                compute.verify_claim(self.cfg, name)
                require(compute.runtime_matches(current[name], compute.setting(self.cfg, name)["device"]),
                        "Unexpected GPU assignment")
            if name in ASSETS:
                assets.prepare(self.assets[name], False)
        for name in names:
            print("Restarting", name, flush=True)
            run("docker", "restart", "--timeout", "40", current[name]["Id"], timeout=70)
            if workers.separate(self.cfg, name):
                ingress = workers.inspect(self, name).get("ingress")
                require(ingress, "Missing worker gateway")
                run("docker", "restart", "--timeout", "20", ingress["Id"], timeout=40)
            self.wait_ready(name, 480)
            require(self.containers()[name]["Id"] == current[name]["Id"], "Container changed unexpectedly")
        wait_for(lambda: routes_ok(self, names), 60, "restarted routes")
