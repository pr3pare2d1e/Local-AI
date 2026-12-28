"""Run the pinned ComfyUI entry point with job-correlated CUDA observations."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import threading
import time
from uuid import UUID, uuid4

import torch
from torch.nn import functional


def physical_device():
    # The CUDA driver exposes the UUID even on WSL systems where per-process
    # NVML accounting or PyTorch's optional uuid property is unavailable.
    driver = ctypes.CDLL("libcuda.so.1")
    count = ctypes.c_int()
    uuid = ctypes.create_string_buffer(16)
    if (driver.cuInit(0) or driver.cuDeviceGetCount(ctypes.byref(count))
            or count.value != 1 or driver.cuDeviceGetUuid(uuid, 0)):
        raise RuntimeError("Expected exactly one verifiable CUDA device")
    return "GPU-" + str(UUID(bytes=uuid.raw))


def monitor(device):
    # Optional WSL counters. These describe the card, never proof of a job.
    sample = Path("/run/evidence/metrics.json")
    while True:
        try:
            fields = subprocess.run(["nvidia-smi", "--query-gpu=uuid,temperature.gpu,utilization.gpu",
                                     "--format=csv,noheader,nounits"], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    check=True, timeout=3, text=True).stdout.strip().split(", ")
            if len(fields) == 3 and fields[0] == device:
                metrics = {"time": time.time(), "run": os.environ["LOCALAI_RUN"]}
                for key, value, limit in zip(("temperature", "utilization"), fields[1:], (140, 100)):
                    if value.isdigit() and int(value) <= limit:
                        metrics[key] = int(value)
                tmp = sample.with_suffix(".tmp")
                tmp.write_text(json.dumps(metrics))
                tmp.replace(sample)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        time.sleep(4)


def main():
    os.environ["LOCALAI_RUN"] = uuid4().hex
    started = time.time()
    spec = json.loads(Path("/run/config/worker.json").read_text())
    if torch.version.cuda != "12.8" or torch.cuda.device_count() != 1:
        raise RuntimeError("Expected one CUDA 12.8 device")
    props = torch.cuda.get_device_properties(0)
    device = physical_device()
    if device != spec["device"]:
        raise RuntimeError("Unexpected CUDA device")
    with open("/opt/comfy/models/checkpoints/sd_turbo.safetensors", "rb") as checkpoint:
        if hashlib.file_digest(checkpoint, "sha256").hexdigest() != spec["files"]["sd_turbo.safetensors"][1]:
            raise RuntimeError("Wrong checkpoint")

    # The gateway can read only this private tmpfs. No request contents or filenames.
    evidence = Path("/run/evidence/observed.json")
    driver = subprocess.check_output(["nvidia-smi", "--query-gpu=driver_version",
                                      "--format=csv,noheader"], timeout=5, text=True).strip()
    observation = {"run": os.environ["LOCALAI_RUN"], "device": device, "name": props.name,
                   "driver": driver, "started": started, "contract": spec["contract"],
                   "convolutions": 0, "cudaMs": 0.0}

    def publish():
        tmp = evidence.with_suffix(".tmp")
        tmp.write_text(json.dumps(observation))
        tmp.replace(evidence)

    publish()
    threading.Thread(target=monitor, args=(device,), daemon=True).start()
    conv2d = functional.conv2d

    def measured(input, weight, *args, **kwargs):
        if not input.is_cuda or not weight.is_cuda:
            return conv2d(input, weight, *args, **kwargs)
        # Sample a small fraction to avoid synchronizing on every layer.
        sample = observation["convolutions"] % 32 == 0
        if sample:
            start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
            start.record()
        result = conv2d(input, weight, *args, **kwargs)
        if result.is_cuda:
            observation["convolutions"] += 1
            if sample:
                end.record()
                end.synchronize()
                observation["cudaMs"] += start.elapsed_time(end)
                publish()
        return result

    functional.conv2d = measured
    sys.path[0] = "/opt/comfy"
    # GrowMask in ComfyUI 0.50 calls numpy() on its intermediate mask.
    # Keep the models on CUDA while allowing that mask to live in host memory.
    sys.argv = ["main.py", "--listen", "0.0.0.0", "--port", "8188", "--highvram", "--fp16-unet",
                "--offline", "--disable-all-custom-nodes", "--disable-manager-ui",
                "--disable-metadata", "--cache-none", "--user-directory", "/work/user",
                "--input-directory", "/work/input", "--output-directory", "/work/output",
                "--temp-directory", "/work/temp", "--disable-auto-launch"]
    runpy.run_path("/opt/comfy/main.py", run_name="__main__")


if __name__ == "__main__":
    main()
