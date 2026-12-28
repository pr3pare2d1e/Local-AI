"""Processor transactions. Only revision-checked select is exposed to the selector."""

import argparse
from functools import partial
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compute
import job_gate
import windows_worker as windows
import remote
import source
import worker_client
import workers
from core import (
    BASE,
    PORTS,
    Problem,
    check_secret,
    docker_ready,
    dotenv,
    locked,
    read_json,
    require,
    run,
    save,
    validate,
    wait_for,
)
from probes import ROUTES, address, probe, read_worker, routes_ok
from project import Project
from stack import Unique


def configured(cfg, role, processor, device, location):
    require(role in compute.ROLES and role in cfg["services"], "Choose an enabled inference role")
    previous = compute.setting(cfg, role)["location"]
    default = "local" if compute.external(cfg, role) and processor == "cpu" else previous
    item = compute.choice(processor, device, location or default)
    updated = {**cfg, "compute": {**cfg.get("compute", {}), role: item}}
    return validate(updated, cfg["mode"])


def single_change(before, after, role):
    """Permit one processor selection OR one paired text model change per journal."""
    if role not in compute.ROLES or role not in before["services"]:
        return False
    if before.get("model", "text") != after.get("model", "text"):
        return role == "llama-cpp" and "model" in after and {**before, "model": after["model"]} == after
    return configured(before, role, **compute.setting(after, role)) == after


def installed(project, load=True):
    """A device change must never promote a new working tree."""
    manifest = (project.release / "SOURCE.sha256").read_bytes()
    project.revision = source.digest(manifest)
    applied = read_json(project.applied)
    require(applied["release"] == project.revision, "Verify the installed release before switching")
    recorded = {
        name: digest for digest, name in (line.split("  ", 1) for line in manifest.decode().splitlines())
    }
    for name, data, _ in source.entries():
        if name.startswith(("docker/", "models/", "scripts/", "runner/", "windows/")):
            require(
                recorded.get(name)
                == source.digest(data)
                == source.digest((project.release / name).read_bytes()),
                "Install the reviewed release before changing processors: " + name,
            )
    if load:
        project.load_definition()
    if "open-webui" in project.enabled:
        workflows = {
            p.name: source.digest(p.read_bytes())
            for p in (project.release / "docker/comfyui/workflows").glob("*.json")
        }
        require(
            workflows and applied["workflows"] == workflows, "Verify the installed Open WebUI workflows first"
        )
        if load:
            require(
                project.build_digest("open-webui") == applied["services"]["open-webui"]["buildInputs"],
                "Deploy the matching Open WebUI workflow release before switching",
            )


def idle(info, role):
    """Do not infer idleness from an error, missing slot or inaccessible queue."""
    port = workers.PORT[role]
    response = read_worker(info, port, "/slots" if role == "llama-cpp" else "/api/queue")
    if role == "llama-cpp":
        require(
            isinstance(response, list)
            and response
            and all(isinstance(slot, dict) and slot.get("is_processing") is False for slot in response),
            "Wait for chat and vision jobs, or verify the unavailable worker is stopped.",
        )
    else:
        require(
            isinstance(response, dict)
            and response.get("queue_running") == []
            and response.get("queue_pending") == [],
            "Wait for image jobs, or verify the unavailable worker is stopped.",
        )


def no_connections(info, port):
    """Check accepted TCP connections, including open WebSockets and uploads."""
    pid = info["State"]["Pid"]
    require(type(pid) is int and pid > 0, "Worker process changed")
    root = Path("/proc") / str(pid) / "net"
    for name in ("tcp", "tcp6"):
        path = root / name
        if name == "tcp6" and not path.exists():
            continue
        for row in path.read_text().splitlines()[1:]:
            fields = row.split()
            if int(fields[1].split(":")[-1], 16) == port and fields[3] in ("01", "03", "08"):
                return False
    return True


def drain(project, role, unpublished=False):
    containers = project.containers()
    gateway = address(containers.get("traefik", {}))
    require(gateway, "Recover Traefik before switching")
    worker = containers.get(role)
    running = worker and worker["State"]["Running"]
    if running and not unpublished:
        idle(worker, role)
    project.private_routes(True, blocked=role)
    host, path = ROUTES[role]
    wait_for(lambda: probe(gateway, 8081, path, host, 404), 15, "closing new provider requests")
    if compute.remote(project.cfg, role) and not unpublished:
        # The local turn or image gate is held. An offline worker retains its
        # reservation and a pending image receipt still prevents this switch.
        try:
            health = remote.request(project, role)
        except worker_client.ERRORS:
            health = None
        if health is not None and health.get("jobs") != 0:
            raise Problem("Wait for the active worker request", 75)
    if running and not unpublished:
        if workers.separate(project.cfg, role):
            ingress = workers.inspect(project, role).get("ingress")
            if ingress and ingress["State"]["Running"]:
                wait_for(lambda: no_connections(ingress, 8443), 105, "private transfers to finish")
        wait_for(lambda: no_connections(worker, workers.PORT[role]), 105, "active transfers to finish")
        idle(worker, role)
        current = project.containers().get(role)
        require(
            current
            and current["Id"] == worker["Id"]
            and current["State"]["StartedAt"] == worker["State"]["StartedAt"],
            "Worker restarted during drain",
        )


def remove_stopped(project, role):
    """Remove only this role's verified replaceable containers. Never remove a volume."""
    containers = project.containers()
    records = workers.inspect(project, role)
    if role in containers:
        require(
            role not in records or records[role]["Id"] == containers[role]["Id"],
            "Conflicting provider identities",
        )
        records[role] = containers[role]
    for name in ("ingress", role):
        if name not in records:
            continue
        item = records[name]
        if item["State"]["Running"]:
            run("docker", "stop", "--timeout", "45", item["Id"], timeout=80)
        require(
            run("docker", "inspect", "--format", "{{.State.Running}}", item["Id"]) == "false",
            "Could not confirm worker shutdown. Its GPU remains reserved.",
        )
        run("docker", "rm", item["Id"])
    require(
        role not in project.containers() and not workers.inspect(project, role),
        "Worker replacement detected. The GPU remains reserved.",
    )


def persist(project, cfg):
    project.adopt(cfg)
    save(project.manifest, json.dumps(cfg, indent=2) + "\n")
    save(project.env_file, dotenv(project.env))
    enabled = project.state / "gpu.enabled"
    if compute.overlays(cfg):
        save(enabled, "Start the recorded GPU workers at boot.\n")
    else:
        enabled.unlink(missing_ok=True)
    project.load_definition()


def checkpoint(project, transaction, phase):
    transaction["phase"] = phase
    save(project.journal, json.dumps(transaction) + "\n")


def activate(project, transaction):
    role = transaction["role"]
    if compute.remote(project.cfg, role):
        remote.activate(project, role)
    elif compute.external(project.cfg, role):
        row = windows.preflight(project)
        windows.assign(project, row)
    else:
        if role == "comfyui":
            job_gate.assign(project, None)
        project.up([role], recreate=True)
        project.wait_ready(role, 600)
    if workers.separate(project.cfg, role):
        wait_for(lambda: workers.connected(project, role), 30, "worker identity and mutual TLS")
    # After this point a request may reach the replacement even on interruption.
    checkpoint(project, transaction, "publishing")
    project.private_routes(True)
    wait_for(lambda: routes_ok(project, [role]), 60, "authenticated inference route")
    project.record([role])


def recovery_target(transaction, mode, finish_cpu=False):
    role, before, after = (transaction[key] for key in ("role", "before", "after"))
    validate(before, mode)
    validate(after, mode)
    require(
        transaction["phase"] in ("pending", "closed", "publishing") and single_change(before, after, role),
        "Mismatched recovery journal",
    )
    if finish_cpu:
        require(
            compute.setting(before, role)["processor"] == "cuda"
            and compute.setting(after, role)["processor"] == "cpu",
            "This interrupted operation was not a GPU to CPU switch",
        )
        return after
    return before


def rollback(project, transaction, finish_cpu=False):
    role, before, after = (transaction[key] for key in ("role", "before", "after"))
    target = recovery_target(transaction, project.mode, finish_cpu)
    require(project.cfg in (before, after), "Mismatched recovery selection")
    phase = transaction["phase"]
    if phase == "pending":
        # No container, reservation or manifest was touched at this point.
        require(project.cfg == before, "Unexpected selection before drain")
        if not finish_cpu:
            project.private_routes(True)
            project.journal.unlink()
            return
    # If the replacement never received traffic it may have failed to boot.
    # Its own health endpoint cannot be a prerequisite for reversing the change.
    drain(project, role, unpublished=phase == "closed")
    checkpoint(project, transaction, "closed")
    remove_stopped(project, role)
    rows = compute.claims().copy()
    for previous in (after, before):
        if rows.get(role) == compute.claim(previous, role):
            del rows[role]
            break
    if compute.setting(target, role)["device"] and not compute.external(target, role):
        rows = compute.allocation(rows, {**target, "compute": {}}, target, role, worker_client.paired_reservations())
    if not (compute.remote(before, role) or compute.remote(after, role)):
        compute.store_claims(rows)
    persist(project, target)
    activate(project, transaction)
    project.journal.unlink()


def switch(project, role, cfg):
    old = project.cfg
    validate(cfg, project.mode)
    require(single_change(old, cfg, role), "Change only one role or model pair at a time")
    model_change = old.get("model", "text") != cfg.get("model", "text")
    old_card = compute.setting(old, role)["device"]
    new_card = compute.setting(cfg, role)["device"]
    require(
        not old_card or not new_card or old_card == new_card,
        "Release the current card by switching to CPU first.",
    )
    if not model_change and compute.setting(old, role) == compute.setting(cfg, role):
        if compute.remote(cfg, role):
            remote.preflight(project, role)
            print("Already assigned. Selection unchanged.")
            return
        if compute.external(cfg, role):
            row = windows.preflight(project)
            windows.assign(project, row)
            project.private_routes(True)
            try:
                wait_for(lambda: routes_ok(project, [role]), 60, "Windows route")
                project.record([role])
            except Exception:
                job_gate.assign(project, "closed")
                raise
            print("Windows worker verified")
            return
        print("Already configured. Use check.sh to verify availability.")
        return
    require(
        not any((BASE / m / "processor-switch.json").exists() for m in PORTS),
        "Recover the interrupted processor change first",
    )
    routes = read_json(project.state / "routes/services.yml")
    require(
        set(routes["http"]["routers"]) == set(project.enabled) - {"traefik"},
        "Recover the gated installation before switching",
    )
    previous = compute.reconciled()
    rows = compute.allocation(previous, old, cfg, role, worker_client.paired_reservations())
    if compute.external(cfg, role):
        require(not old_card, "Select local CPU before changing remote assignment")
        # Ensure Windows cannot become the only prepared image provider.
        project.check_prepared(role)
    if old_card or new_card:
        compute.audit_devices(old, previous)
    current = project.containers().get(role)
    if current and current["State"]["Running"]:
        idle(current, role)
    if new_card and not compute.external(cfg, role):
        compute.preflight(cfg, role, current)
    with project.candidate(cfg) as candidate:
        candidate.check_prepared(role)
        if new_card and not old_card and not compute.external(cfg, role):
            compute.smoke(cfg, role, candidate.image_id(role))
        if workers.separate(cfg, role):
            workers.stage(candidate, role, preview=True)
    # The previous image and any different model pair must be available offline.
    if compute.external(old, role):
        require(not new_card, "Switch Windows images to CPU before reassigning the role")
    elif model_change:
        project.check_prepared(role)
    else:
        project.check_image(role)
    if current:
        require(current["Image"] == project.image_id(role), "Resolve pending image changes before switching")
        require(
            compute.runtime_matches(current, old_card),
            "Confirm the existing worker's device before switching",
        )
    transaction = {"before": old, "after": cfg, "role": role}
    # Until drain succeeds the old provider is still present. A failed
    # drain only needs its routes reopened, with no container replacement.
    checkpoint(project, transaction, "pending")
    try:
        drain(project, role)
    except Exception:
        project.private_routes(True)
        project.journal.unlink()
        raise
    # After this checkpoint the old provider may have been removed. Leave
    # the journal in place until activation or a full rollback succeeds.
    try:
        checkpoint(project, transaction, "closed")
        if role == "comfyui":
            job_gate.assign(project, "closed")
        remove_stopped(project, role)
        if not (compute.remote(old, role) or compute.remote(cfg, role)):
            compute.store_claims(rows)
        persist(project, cfg)
        activate(project, transaction)
    except Exception:
        print("Switch failed. Restoring the previous selection.", file=sys.stderr)
        rollback(project, transaction)
        raise
    project.journal.unlink()
    print(role, "is ready:", json.dumps(compute.setting(project.cfg, role)))


def target(project, role):
    data = remote.destination(project, role)
    return configured(project.cfg, role, "cuda", data["device"], "remote")


def select(project, role, destination, revision):
    from contextlib import nullcontext

    audit = nullcontext()
    if source.ROOT != project.release and "backend" in project.enabled:
        # The selector already records requests executed from the installed release.
        sys.path.insert(0, str(source.ROOT / "runner"))
        try:
            from runner import terminal_audit
        finally:
            sys.path.pop(0)
        audit = terminal_audit(project.state, role, destination, revision)
    with audit:
        options = remote.selector(project, role)
        if not options or revision != options["revision"] or destination not in options["destinations"]:
            raise Problem("Selection changed or unprepared. Refresh and confirm again.", 77)
        cfg = (
            target(project, role)
            if destination == "gpu"
            else configured(project.cfg, role, "cpu", None, "local")
        )
        if compute.setting(cfg, role) == compute.setting(project.cfg, role):
            raise Problem("Already selected. Refresh status.", 77)
        with job_gate.guard(project, role):
            # Consume the browser or CLI confirmation before publishing a route.
            # A second submission must obtain a fresh revision, even on failure.
            remote.rotate(project)
            switch(project, role, cfg)


def main(argv):
    parser = argparse.ArgumentParser(prog="processor.sh", allow_abbrev=False)
    parser.add_argument("--mode", choices=PORTS, action=Unique)
    parser.add_argument(
        "action",
        choices=(
            "list",
            "prepare",
            "set",
            "recover",
            "release",
            "reconcile",
            "bridge",
            "drain",
            "configure",
            "export",
            "select",
            "choices",
        ),
    )
    parser.add_argument("role", nargs="?", choices=compute.ROLES)
    parser.add_argument("processor", nargs="?", choices=("cpu", "cuda", "gpu"))
    parser.add_argument("--profile", type=Path, action=Unique)
    parser.add_argument("--revision", action=Unique)
    parser.add_argument("--device", action=Unique, help="One physical GPU UUID from list")
    parser.add_argument("--location", action=Unique, choices=("local", "worker", "external"))
    parser.add_argument(
        "--finish-cpu",
        action="store_true",
        help="During recovery only, complete a previously requested GPU to CPU switch",
    )
    args = parser.parse_args(argv)
    require(os.geteuid() == 0, "Run with sudo on Ubuntu")
    require(not args.finish_cpu or args.action == "recover", "--finish-cpu requires recover")
    require(bool(args.profile) == (args.action == "configure"), "Use --profile only with configure")
    require(bool(args.revision) == (args.action == "select"), "Use --revision only with select")
    if args.action in ("list", "recover", "release", "reconcile", "bridge", "drain", "configure", "choices"):
        require(not any((args.role, args.processor, args.device, args.location)), "Unexpected selection")
    elif args.action == "export":
        require(
            args.role and not any((args.processor, args.device, args.location)), "Supply just the worker role"
        )
    elif args.action == "select":
        require(
            args.role and args.processor in ("cpu", "gpu") and not args.device and not args.location,
            "Supply the role, cpu or gpu, and --revision",
        )
    else:
        require(args.role and args.processor in ("cpu", "cuda"), "Supply the role and cpu or cuda")
    if args.action == "list":
        print("Reserved GPUs:", json.dumps(compute.claims(), indent=2))
        print("Private GPU reservations:", json.dumps(sorted(remote.reserved())))
        print("Windows GPU reservations:", json.dumps(list(worker_client.paired_reservations()), indent=2))
        try:
            print(json.dumps(compute.inventory(), indent=2))
        except Problem as exc:
            print(exc, "CPU processing remains available.")
        return

    docker_ready()
    mode = args.mode or "deploy"
    with locked(mode):
        project = Project(mode)
        if args.action == "recover":
            with locked("processors"):
                check_secret(project.journal)
                project.existing(check_data=False, modifying=False)
                require(
                    str(source.ROOT) == project.cfg["source"] or source.ROOT == project.release,
                    "Use the installed working copy",
                )
                project.verify_state(check_env=False)
                transaction = read_json(project.journal)
                # The journal may be newer than either of these two files.
                # Recover from the trusted snapshot, never from an arbitrary image tag.
                require(
                    project.cfg in (transaction["before"], transaction["after"]),
                    "Unrecognized installation identity",
                )
                installed(project, load=False)
                require(transaction["role"] in compute.ROLES, "Unexpected processor journal")
                target = recovery_target(transaction, mode, args.finish_cpu)
                with project.candidate(target) as candidate:
                    candidate.check_prepared(transaction["role"])
                with job_gate.guard(project, transaction["role"]):
                    rollback(project, transaction, args.finish_cpu)
                print(
                    "Recovered",
                    transaction["role"],
                    json.dumps(compute.setting(project.cfg, transaction["role"])),
                )
            return
        project.existing()
        installed(project)
        if args.action in ("configure", "export", "choices", "select"):
            with locked("processors"):
                if args.action == "configure":
                    require(
                        source.ROOT != project.release, "Import credentials from the operator working copy"
                    )
                    remote.configure(project, args.profile)
                elif args.action == "export":
                    project.adopt(target(project, args.role))
                    print(json.dumps(remote.definition(project, args.role)))
                elif args.action == "choices":
                    print(json.dumps({r: remote.selector(project, r) for r in compute.ROLES}))
                else:
                    select(project, args.role, args.processor, args.revision)
            return
        if args.action == "bridge":
            print(windows.bridge(project))
            return
        if args.action in ("release", "reconcile", "drain"):
            with locked("processors"):
                if args.action == "release":
                    print(
                        "Windows release confirmed."
                        if windows.accept_stop(project)
                        else "No matching stop record."
                    )
                elif args.action == "drain":
                    windows.drain(project)
                    print("Windows worker idle. Stop it locally on Windows.")
                else:
                    transport = (partial(remote.request, role="comfyui")
                                 if compute.remote(project.cfg, "comfyui") else windows.request)
                    print(job_gate.reconcile_worker(project, transport))
            return
        cfg = configured(project.cfg, args.role, args.processor, args.device, args.location)
        require(
            not compute.remote(project.cfg, args.role) and not compute.remote(cfg, args.role),
            "Use choices and select for a configured private worker",
        )
        require(
            not (compute.external(cfg, args.role) and (project.state / remote.PROFILE).exists()),
            "Use the registered private worker instead of the retired relay",
        )
        if args.action == "prepare":
            with project.candidate(cfg) as candidate:
                if compute.external(cfg, args.role):
                    windows.preflight(candidate)
                else:
                    candidate.prepare([args.role], reuse=True)
            print("Prepared. Running services unchanged.")
        else:
            with locked("processors"):
                if args.device:
                    require(args.device not in remote.reserved(), "GPU reserved for a private endpoint")
                if args.role == "comfyui":
                    windows.accept_stop(project)
                with job_gate.guard(project, args.role):
                    switch(project, args.role, cfg)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main(sys.argv[1:])
    except Problem as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(exc.code)
    except worker_client.ERRORS as exc:
        sys.exit("Processor change stopped. Check the private log and switch journal. " + type(exc).__name__)
