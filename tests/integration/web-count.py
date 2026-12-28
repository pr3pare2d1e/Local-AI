"""Count only sanitized search-route requests during a recorded browser exercise."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import ENV, PORTS, require
from project import Project


def instant(value):
    when = datetime.fromisoformat(value)
    require(when.tzinfo is not None, "Use a timestamp with a UTC offset")
    return when.astimezone(timezone.utc)


def measure(mode, start, end, expected):
    require(start < end, "Expected a nonempty time window")
    app = Project(mode).existing()
    lab.guard(app)
    services = app.containers()
    gateway = services["traefik"]
    require(instant(gateway["State"]["StartedAt"]) < start, "Gateway changed during the test")
    result = subprocess.run(
        ["docker", "logs", "--since", start.isoformat(), "--until", end.isoformat(), gateway["Id"]],
        cwd="/", env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90, check=True,
    )
    counts = Counter()
    all_routes = Counter()
    for line in result.stdout.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        name = row.get("RouterName", "").partition("@")[0]
        if name:
            all_routes[name] += 1
        if name == "searxng":
            counts[int(row["DownstreamStatus"])] += 1
    require(all_routes["open-webui"] and all_routes["llama-cpp"], "No chat and inference traffic in window")
    print(json.dumps({"from": start.isoformat(), "to": end.isoformat(), "mode": mode, "routes": all_routes,
                      "search_status": counts, "search_count": sum(counts.values())}, sort_keys=True))
    if expected == "off":
        require(not counts, "Search traffic during opt-out")
    elif expected == "live":
        require(counts[200] > 0, "No successful search request")
    else:
        require(counts and all(code >= 500 for code in counts), "Unexpected search result during outage")
        # Do not echo a log line or query on failure. A missing warning would
        # make this inconclusive, even with the expected Traefik error.
        app = services["open-webui"]
        require(instant(app["State"]["StartedAt"]) < start, "WebUI changed during the test")
        logs = subprocess.run(
            ["docker", "logs", "--since", start.isoformat(), "--until", end.isoformat(), app["Id"]],
            cwd="/", env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90, check=True,
        ).stdout
        require(b"Public search failed (" in logs, "No sanitized failure diagnostic")
        require(b"/search?q=" not in logs and b"search_web error:" not in logs, "Search terms exposed in logs")
        print("WebUI reported a typed failure without a query URL")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=PORTS, default="deploy")
    parser.add_argument("--since", type=instant, required=True)
    parser.add_argument("--until", type=instant, default=datetime.now(timezone.utc))
    parser.add_argument("expected", choices=("off", "live", "outage"))
    args = parser.parse_args()
    measure(args.mode, args.since, args.until, args.expected)
