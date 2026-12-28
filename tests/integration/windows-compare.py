"""Compare only the dedicated VM CPU / Windows CUDA experiment. No live access."""
import argparse
from collections import defaultdict
import math
from pathlib import Path
import re
from statistics import median
import sys
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import IMAGE, TEXT, load, overlap_seconds

CASES = ("generate", "edit", "recolor", "combined")
PHASES = ("cold-process", "warm-up", "warm")
CPU = {"processor": "cpu", "location": "local", "device": None}
HASH = re.compile("[a-f0-9]{64}")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def valid_id(value):
    return isinstance(value, str) and str(UUID(value)) == value and UUID(value).version == 4


def validate(rows, gpu):
    check(rows, "Missing measurements")
    selection = rows[0]["selection"]
    check(set(selection) == {TEXT, IMAGE} and selection[TEXT] == CPU, "Chat must stay on the VM CPU")
    if gpu:
        card = selection[IMAGE]["device"]
        check(isinstance(card, str) and card.startswith("GPU-") and str(UUID(card[4:])) == card[4:]
              and selection[IMAGE] in ({"processor": "cuda", "location": where, "device": card}
                                       for where in ("external", "remote")),
              "Expected the paired Windows GPU")
    else:
        check(selection[IMAGE] == CPU, "Expected the VM CPU baseline")
    groups = defaultdict(list)
    requests, prompts = set(), set()
    for row in rows:
        case, phase = row["case"], row["phase"]
        check(row["selection"] == selection and case in CASES and phase in PHASES, "Changed trial configuration")
        check(re.fullmatch("[0-9a-f]{32}", row["run"]), "Missing process identity")
        check(valid_id(row["request"]) and row["request"] not in requests and valid_id(row["prompt_id"])
              and row["prompt_id"] not in prompts, "Missing or duplicate request or prompt")
        requests.add(row["request"])
        prompts.add(row["prompt_id"])
        check(type(row["ordinal"]) is int and row["ordinal"] >= 1, "Invalid process sample number")
        check(positive(row["startupS"]) if phase == "cold-process" else row["startupS"] is None,
              "Record launch time separately for each cold process")
        image = row["timing"][IMAGE]
        check(positive(image["totalS"]) and image["size"] == [512, 512] and HASH.fullmatch(image["sha256"])
              and image["sha256"] == image["storedSha256"], "Missing saved 512 x 512 image")
        if case == "combined":
            chat = row["timing"][TEXT]
            check(all(positive(chat[k]) for k in ("firstTokenS", "totalS", "tokens", "endToEndTokensPerS"))
                  and chat["firstTokenS"] <= chat["totalS"], "Incomplete combined chat")
            overlap_seconds(row)
        proof = row["receipt"]
        if gpu:
            check(proof["state"] == "saved" and all(proof[k] == row[k] for k in
                  ("run", "request", "prompt_id", "ordinal")) and type(proof["ordinal"]) is int
                  and proof["workflow"] == ("generate" if case == "combined" else case)
                  and proof.get("inputSha256") == (row["control"] if case in ("edit", "recolor") else None)
                  and proof["outputSha256"] == image["storedSha256"]
                  and positive(proof["cudaMs"]) and type(proof["cudaConvolutions"]) is int
                  and proof["cudaConvolutions"] > 0, "Missing job-correlated CUDA work or saved output")
        else:
            check(proof is None, "Unexpected external receipt for CPU")
        groups[row["run"]].append(row)
    for group in groups.values():
        group.sort(key=lambda row: row["ordinal"])
        check(len({r["case"] for r in group}) == 1
              and [r["ordinal"] for r in group] == list(range(1, len(group) + 1))
              and [r["phase"] for r in group] == ["cold-process", "warm-up"] + ["warm"] * (len(group) - 2),
              "Expected independent first requests and a separate warm-up per process")


def compare(baseline, candidate):
    rows = baseline + candidate
    check(all("error" not in row for row in rows), "Trial errors recorded. Review failures before acceptance")
    validate(baseline, False)
    validate(candidate, True)
    for key in ("lab", "installation", "release", "inputs", "control"):
        check(all(isinstance(r.get(key), str) and HASH.fullmatch(r[key]) and r[key] == rows[0][key] for r in rows),
              "Different or invalid lab, installation, release, model, prompts, seed or workflows")
    ok = True
    print("Medians in seconds, including upload, retrieval and verified local save")
    print("Case        Phase          CPU     Windows    Ratio      Samples")
    for case in CASES:
        for phase in PHASES:
            groups = [[r for r in source if r["case"] == case and r["phase"] == phase]
                      for source in (baseline, candidate)]
            check(all(len(group) >= 3 for group in groups), f"Need at least three {case} {phase} samples per path")
            before, after = (median(r["timing"][IMAGE]["totalS"] for r in group) for group in groups)
            print(f"{case:11} {phase:12} {before:8.3f} {after:9.3f} {before/after:8.2f}x"
                  f"   {len(groups[0])}/{len(groups[1])}")
            if phase == "cold-process":
                print("  Process start to ready (CPU / Windows): " +
                      " / ".join(f"{median(r['startupS'] for r in group):.3f}s" for group in groups))
            if phase == "warm" and case != "combined":
                ok &= after < before
            if case == "combined":
                for name, group in zip(("VM CPU", "Windows"), groups):
                    chat = [r["timing"][TEXT] for r in group]
                    print(f"  {name} CPU chat: first {median(c['firstTokenS'] for c in chat):.3f}s, "
                          f"total {median(c['totalS'] for c in chat):.3f}s, "
                          f"{median(c['endToEndTokensPerS'] for c in chat):.2f} tokens/s, "
                          f"minimum overlap {min(map(overlap_seconds, group)):.3f}s")
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cpu", type=Path)
    parser.add_argument("windows", type=Path)
    args = parser.parse_args()
    try:
        if not compare(load(args.cpu), load(args.windows)):
            raise SystemExit("At least one warm image workflow did not accelerate.")
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise SystemExit(f"Invalid measurement. {exc}") from None
    print("Faster warm image medians. Check quality, cold startup, chat and stability separately.")
