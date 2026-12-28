"""Join sanitized browser timings with Linux memory samples using UTC."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re


def instant(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamps must include a time zone")
    return dt.astimezone(timezone.utc)


def usage(samples, start, end):
    rows = [(ts, values) for ts, values in samples if start <= ts <= end]
    if not rows:
        return {"samples": 0, "coverage": "missing"}
    stamps = [start, *(ts for ts, _ in rows), end]
    gap = max((b - a).total_seconds() for a, b in zip(stamps, stamps[1:]))
    result = {"samples": len(rows), "coverage": "partial" if gap > 20 else "sampled",
              "max_gap_seconds": round(gap, 1)}
    for field in ("guest_active_MiB", "swap_MiB", "disk_used_MiB", "memory_stall_10s_pct",
                  "open-webui_MiB", "llama-cpp_MiB", "comfyui_MiB"):
        values = [float(row[field]) for _, row in rows if row.get(field)]
        if values:
            result["peak_" + field] = max(values)
    result["disk_growth_MiB"] = int(rows[-1][1]["disk_used_MiB"]) - int(rows[0][1]["disk_used_MiB"])
    return result


def summarize(args):
    samples = []
    for path in args.resources:
        with path.open(encoding="utf-8", newline="") as stream:
            samples.extend((instant(row["UTC"]), row) for row in csv.DictReader(stream))
    samples.sort(key=lambda pair: pair[0])
    if not samples:
        raise ValueError("No resource samples")
    target = samples[0][1].get("lab")
    if not target or not re.fullmatch("[a-f0-9]{64}", target) or any(r.get("lab") != target for _, r in samples):
        raise ValueError("Missing or mixed lab records")
    print(json.dumps({"lab": target, "from": samples[0][0].isoformat(), "to": samples[-1][0].isoformat(),
                      **usage(samples, samples[0][0], samples[-1][0])}))
    with args.runs.open(encoding="utf-8") as stream:
        runs = sorted((json.loads(line) for line in stream if line.strip()), key=lambda row: row["started"])
    for run in runs:
        if run["port"] != args.port or (args.since and instant(run["started"]) < args.since):
            continue
        if run.get("lab") != target:
            raise ValueError("Browser and sampler belong to different labs")
        name = run["test"] + ("/" + run["variant"] if run["variant"] else "")
        if not re.fullmatch(r"[a-z0-9,/-]{1,180}", name):
            raise ValueError("Unsupported test name")
        start, end = instant(run["started"]), instant(run["ended"])
        if start > end:
            raise ValueError("Negative run duration")
        print(json.dumps({"start": start.isoformat(), "test": name, "pass": run["passed"] is True,
                          "elapsed_seconds": round((end - start).total_seconds(), 1),
                          "turns": [{"visible_s": round(t["firstVisibleMs"] / 1000, 2)
                                     if t["firstVisibleMs"] is not None else None,
                                     "elapsed_s": round(t["totalMs"] / 1000, 2)} for t in run["timings"]],
                          **usage(samples, start, end)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--resources", nargs="+", required=True, type=Path, help="CSV files from one VM and mode")
    parser.add_argument("--runs", required=True, type=Path, help="Private runs.jsonl from the browser tests")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--since", type=instant)
    summarize(parser.parse_args())
