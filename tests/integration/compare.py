"""Compare like-for-like JSONL from the dedicated lab. Prints performance, never prompt data."""
import argparse
import json
import math
import re
from pathlib import Path
from statistics import median
from uuid import UUID

TEXT, IMAGE = "llama-cpp", "comfyui"
ROLES = {"chat": (TEXT,), "vision": (TEXT,), "generate": (IMAGE,), "edit": (IMAGE,),
         "recolor": (IMAGE,), "combined": (TEXT, IMAGE)}


def load(path):
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not records:
        raise ValueError("No benchmark samples")
    return records


def overlap_seconds(sample):
    durations = [sample["timing"][role]["totalS"] for role in ROLES["combined"]]
    if "requestOverlapS" in sample:
        value = sample["requestOverlapS"]
    else:
        # Earlier measurements include the complete sampling window. Time
        # above that window is a conservative lower bound on overlap.
        window = sample.get("sampleWindowS")
        if type(window) not in (float, int) or not math.isfinite(window):
            raise ValueError("Missing combined request window")
        value = sum(durations) - window - 0.002  # account for rounding to ms
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 < value <= min(durations) + 0.001:
        raise ValueError("Could not verify combined request overlap")
    return value


def validate(rows):
    if not rows:
        raise ValueError("No benchmark samples")
    if not all(isinstance(row.get("lab"), str) and re.fullmatch("[0-9a-f]{64}", row["lab"])
               and row["lab"] == rows[0]["lab"] for row in rows):
        raise ValueError("Different or missing lab identity")
    if any(len({sample[key] for sample in rows}) != 1 for key in ("release", "inputs", "installation", "model")):
        raise ValueError("Different installation, release, model or inputs")
    for sample in rows:
        if set(sample["selection"]) != {TEXT, IMAGE}:
            raise ValueError("Expected both inference roles")
        case = sample.get("case")
        if case not in ROLES or sample.get("phase") not in ("cold-process", "initial", "warm"):
            raise ValueError("Unknown benchmark case or phase")
        for selection in sample["selection"].values():
            processor, device = selection["processor"], selection["device"]
            if selection["location"] not in ("local", "worker") or processor not in ("cpu", "cuda"):
                raise ValueError("Invalid worker selection")
            if processor == "cpu":
                if device is not None:
                    raise ValueError("CPU worker with a GPU reservation")
            elif not isinstance(device, str) or not device.startswith("GPU-") or str(UUID(device[4:])) != device[4:]:
                raise ValueError("Invalid physical device UUID")
        devices = [s["device"] for s in sample["selection"].values() if s["device"]]
        if len(set(devices)) != len(devices):
            raise ValueError("GPU configuration must use distinct devices")
        # A hybrid run still needs the other half of the combined workload.
        for role in ROLES[case]:
            duration = sample.get("timing", {}).get(role, {}).get("totalS")
            if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
                raise ValueError(f"Missing or invalid duration for {case} {role}")
            if sample["selection"][role]["device"]:
                memory = sample.get("sampled", {}).get(role, {}).get("processGPUAfterMiB")
                if type(memory) is not int or memory <= 0:
                    raise ValueError(f"Unverified GPU execution for {case} {role}")
        if case == "combined":
            overlap_seconds(sample)


def summary(rows):
    """Group a single selection without making any claim about acceleration."""
    validate(rows)
    selection = rows[0]["selection"]
    if any(row["selection"] != selection for row in rows):
        raise ValueError("Use one processor configuration per file")
    print("Median seconds and decode rate per job. RAM and whole-card VRAM show sampled peaks.")
    print("Case      Phase        Role      Mode     N  Ready s  First s   Total s  Tok/s    CPU s  RAM MiB  VRAM MiB")
    for case, roles in ROLES.items():
        for phase in ("cold-process", "initial", "warm"):
            group = [row for row in rows if (row["case"], row["phase"]) == (case, phase)]
            if not group:
                continue
            for role in roles:
                def column(section, key=None, peak=False):
                    values = [item.get(section, {}).get(role) for item in group]
                    if key:
                        values = [v.get(key) if isinstance(v, dict) else None for v in values]
                    if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
                        return "-"
                    return str(max(values)) if peak else f"{median(values):.2f}"

                print(f"{case:9} {phase:12} {role:9} {selection[role]['processor']:6} {len(group):3} "
                      f"{column('restartToReadyS'):>8} {column('timing', 'firstTokenS'):>8} "
                      f"{column('timing', 'totalS'):>9} {column('timing', 'decodeTokensPerS'):>6} "
                      f"{column('sampled', 'cpuSeconds'):>8} {column('sampled', 'ramMiB', True):>8} "
                      f"{column('sampled', 'usedMiB', True):>9}")
    concurrent = [overlap_seconds(r) for r in rows if r["case"] == "combined"]
    if concurrent:
        print(f"Minimum verified time with both requests in flight: {min(concurrent):.3f}s")


def compare(baseline, candidate):
    if not baseline or not candidate:
        raise ValueError("Provide both CPU and accelerated measurements")
    validate(baseline + candidate)
    if any(setting["processor"] != "cpu" for sample in baseline for setting in sample["selection"].values()):
        raise ValueError("Use a CPU-only baseline")
    if any(sample["selection"] != candidate[0]["selection"] for sample in candidate):
        raise ValueError("Use one GPU configuration per file")
    settings = candidate[0]["selection"]
    if not any(s["processor"] == "cuda" for s in settings.values()):
        raise ValueError("No accelerator selected")
    if any(sample["selection"][role]["location"] != settings[role]["location"]
           for sample in baseline for role in settings):
        raise ValueError("Worker location changed")
    ok = True
    for case, roles in ROLES.items():
        measured = [role for role in roles if settings[role]["processor"] == "cuda"]
        if not measured:
            continue
        for phase in ("cold-process", "warm"):
            before, after = ([item for item in group if item["case"] == case and item["phase"] == phase]
                             for group in (baseline, candidate))
            if not before or not after:
                raise ValueError("Missing " + case + " " + phase + " samples")
            for role in measured:
                durations = [[item["timing"][role]["totalS"] for item in group] for group in (before, after)]
                cpu, gpu = map(median, durations)
                print(f"{case:9} {phase:12} {role:9} median {cpu:.3f}s → {gpu:.3f}s   {cpu/gpu:.2f}×")
                ok = ok and gpu < cpu
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path, help="CPU baseline, or one configuration with --summary")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("accelerated", type=Path, nargs="?")
    action.add_argument("--summary", action="store_true", help="Summarize one file without claiming acceleration")
    args = parser.parse_args()
    try:
        if args.summary:
            summary(load(args.baseline))
        elif compare(load(args.baseline), load(args.accelerated)):
            print("Measured speedup in all selected workloads. Verify saved outputs and model quality separately.")
        else:
            raise SystemExit("At least one workload did not accelerate. Keep performance acceptance open.")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise SystemExit(f"Invalid benchmark file. {error}") from None
