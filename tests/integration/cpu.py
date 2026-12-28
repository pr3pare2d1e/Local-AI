"""Compare llama.cpp prompt processing on the lab CPU using synthetic text.

Use the exact installed image and read-only weight pair in a temporary container
with no network and no application mounts. No prompt goes to the real chatbot.
"""
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import statistics
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import locked, read_json, require, run, wait_for
from project import Project
from probes import address


def benchmark(mode, variants):
    app = Project(mode).existing()
    print("Verified disposable lab", lab.guard(app), flush=True)
    app.validate_owner()
    services = app.containers()
    recorded = read_json(app.applied)["services"]["llama-cpp"]
    image = services["llama-cpp"]["Image"]
    require(re.fullmatch("sha256:[a-f0-9]{64}", image) and image == recorded["image"], "Unexpected model runtime")
    require(len(os.sched_getaffinity(0)) >= max(variants), "Too few CPUs for this comparison")
    network = HTTPConnection(address(services["traefik"]), 8081, timeout=12)

    def load(host, path):
        network.request("GET", path, headers={"Host": host})
        with network.getresponse() as resp:
            require(resp.status == 200, "Confirm that the lab is idle")
            return json.load(resp)

    require(not any(s["is_processing"] for s in load("text.ai.test", "/slots")), "Active chat")
    queue = load("images.ai.test", "/api/queue")
    require(not queue["queue_pending"] and not queue["queue_running"], "Active image job")
    network.close()
    for threads in variants:
        command = [
            "docker", "run", "-d", "--rm", "--pull=never", "--network=none", "--read-only",
            "--security-opt=no-new-privileges", "--cap-drop=ALL", "--user=65532:65532", "--tmpfs=/tmp",
            "--env-file", app.release / "docker/llama-cpp/cpu.conf",
            "--mount", "type=bind,src=" + app.env["TEXT_PATH"] + ",dst=/models,readonly", image,
            "--model", "/models/" + app.env["TEXT_FILE"], "--mmproj", "/models/" + app.env["PROJECTOR_FILE"],
            "--offline", "--host", "127.0.0.1", "--port", "8080", "--no-warmup", "--parallel", "1",
            "--threads", "4", "--threads-batch", str(threads), "--poll", "0", "--poll-batch", "0",
            "--ctx-size", "8192", "--n-gpu-layers", "0", "--reasoning", "off",
        ]
        identifier = run(*command, timeout=90)
        require(re.fullmatch("[a-f0-9]{64}", identifier), "Expected a disposable benchmark container")
        try:
            def ready():
                return run("docker", "exec", identifier, "curl", "-fsS", "http://127.0.0.1:8080/health",
                           optional=True, timeout=15)

            wait_for(ready, 240, "disposable benchmark server")
            results = []
            for step in range(3):
                prompt = ("On the coast a lighthouse guides ships safely into the harbour. " * 10
                          if step else "One two three four")
                body = {"prompt": prompt, "temperature": 0, "seed": 7, "n_predict": 20 if step else 2,
                        "cache_prompt": False, "ignore_eos": True, "stream": False}
                data = run("docker", "exec", "-i", identifier, "curl", "-fsS", "--max-time", "400",
                           "-H", "Content-Type: application/json", "--data-binary", "@-",
                           "http://127.0.0.1:8080/completion", stdin=json.dumps(body), timeout=420)
                if not step:
                    continue
                timings = json.loads(data)["timings"]
                require(timings["prompt_n"] >= 100 and timings["predicted_n"] == 20, "Incomplete comparison")
                results.append((timings["prompt_per_second"], timings["predicted_per_second"]))
                print("Batch threads", threads, "run", step, "prompt tokens", timings["prompt_n"],
                      "prompt and generation t/s", *(round(v, 2) for v in results[-1]), flush=True)
            print("Batch threads", threads, "median t/s", *(round(statistics.median(c), 2)
                                                              for c in zip(*results)), flush=True)
        finally:
            run("docker", "stop", "--time", "20", identifier, timeout=55, optional=True)
            wait_for(lambda: not run("docker", "ps", "-aq", "--filter", "id=" + identifier),
                     40, "disposable container removal")
    require(services["llama-cpp"]["Id"] == app.containers()["llama-cpp"]["Id"], "Installed service changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("dev", "deploy"), required=True)
    parser.add_argument("--dedicated-lab", action="store_true", required=True)
    parser.add_argument("--compare", nargs="+", type=int, choices=(2, 3, 4), default=[2, 4])
    args = parser.parse_args()
    with locked(args.mode):
        benchmark(args.mode, args.compare)
