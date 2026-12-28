"""Manual commissioning only. No daemon, polling trigger, automatic retries or real user input."""
from concurrent.futures import ThreadPoolExecutor
import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "scripts/lib")]
import benchmark
import compute
import job_gate
import processor
import remote
from core import Problem, locked, require, utc
from probes import address, report
import lab
from project import Project

spec = spec_from_file_location("image_trial", HERE / "windows-benchmark.py")
images = module_from_spec(spec)
spec.loader.exec_module(images)
TEXT, IMAGE = compute.ROLES


def isolated(project):
    require(project.mode == "deploy", "Use the disposable deploy installation")
    return lab.guard(project)


def progress(samples, start, end):
    """Two samples taken wholly within the common request interval must both advance."""
    first = None
    for sample in samples:
        if sample["begin"] < start or sample["end"] > end or not all(sample.get(r) for r in (TEXT, IMAGE)):
            continue
        if first is None:
            first = sample
        elif sample["begin"] > first["end"] and all(sample[r] > first[r] for r in (TEXT, IMAGE)):
            return {"before": first, "after": sample}
    raise Problem("Overlap lacks evidence of concurrent GPU progress. Keep the trial unqualified.")


def observe(project, role, runs, requests, cases, terminal=False):
    data = remote.request(project, role)
    generation = remote.validate_health(project, role, data)
    require(generation == runs[role], "Worker restarted during the trial")
    event = data.get("lastProof" if terminal else "activeProof")
    if not event and not terminal:
        return None
    require(remote.proven({**data, "lastProof": event}, role)
            and event["request"] == requests[role] and event["kind"] == cases[role],
            "No matching request-specific CUDA proof")
    return event["operations"]


def trial(project, cases, target):
    roles = list(cases)
    for name in roles:
        require(compute.remote(project.cfg, name), "Select the requested GPU route first")
    require(report(project, True)["healthy"], "Start on a healthy installation")
    runs = {r: remote.preflight(project, r) for r in roles}
    folder = Path(tempfile.mkdtemp(prefix="gpu-proof-", dir=project.state))
    print("Private trial files:", folder, file=sys.stderr, flush=True)
    ip = address(project.containers()["traefik"])
    ids = {}
    samples = []
    result = {"lab": target, "at": utc(), "release": project.revision, "cases": cases, "runs": runs,
              "contracts": {r: remote.definition(project, r)["contract"] for r in roles}}
    fd = os.open(job_gate.prepare(project), os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            if IMAGE in roles:
                require(job_gate.assignment(project) == "remote", "Image route is not ready")
                journal = images.Job(fd, runs[IMAGE], job_gate.prepare(project))
                ids[IMAGE] = journal.request
                picture = pool.submit(images.image_job, project, ip, folder, cases[IMAGE],
                                      runs[IMAGE], None, journal)
            if TEXT in roles:
                ids[TEXT] = str(uuid4())
                reply = pool.submit(benchmark.text_job, ip, cases[TEXT] == "vision", ids[TEXT])
            if len(roles) == 2:
                while not (picture.done() or reply.done()):
                    row = {"begin": time.monotonic()}
                    probes = {r: pool.submit(observe, project, r, runs, ids, cases) for r in roles}
                    row.update({r: probe.result() for r, probe in probes.items()})
                    row["end"] = time.monotonic()
                    samples.append(row)
                    time.sleep(0.05)
            if IMAGE in roles:
                timing, i_interval, proof = picture.result()
                result[IMAGE] = {**timing, **proof}
            if TEXT in roles:
                timing, t_interval, text = reply.result()
                result[TEXT] = {**timing, "request":ids[TEXT],
                                "storedSha256": images.store(folder, ids[TEXT] + ".txt", text)}
            result["completedOperations"] = {r: observe(project, r, runs, ids, cases, True) for r in roles}
            if len(roles) == 2:
                result["overlapSeconds"] = benchmark.overlap([i_interval, t_interval])
                result["progress"] = progress(samples, max(i_interval[0], t_interval[0]),
                                              min(i_interval[1], t_interval[1]))
    finally:
        os.close(fd)
    print(json.dumps(result, allow_nan=False), flush=True)


CASES = {
    "generate": {IMAGE: "generate"}, "edit": {IMAGE: "edit"}, "recolor": {IMAGE: "recolor"},
    "chat": {TEXT: "chat"}, "vision": {TEXT: "vision"},
    "chat-generate": {TEXT: "chat", IMAGE: "generate"},
    "vision-edit": {TEXT: "vision", IMAGE: "edit"}
}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dedicated-lab", required=True, action="store_true")
    parser.add_argument("case", choices=CASES)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        require(os.geteuid() == 0, "Use sudo on the acceptance guest")
        with locked("deploy"):
            app = Project("deploy").existing()
            target = isolated(app)
            processor.installed(app)
            with job_gate.guard(app, TEXT), job_gate.hold(app):
                trial(app, CASES[args.case], target)
    except Exception as exc:
        raise SystemExit("Trial stopped. Check previous saves and requests before retrying. " +
                         (str(exc) if isinstance(exc, Problem) else type(exc).__name__)) from None
