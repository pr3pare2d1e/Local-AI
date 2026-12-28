"""Record guest and container memory pressure during a bounded, foreground acceptance run."""
import argparse
import csv
from pathlib import Path
import shutil
import sys
import time

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts/lib"), str(Path(__file__).resolve().parent)]
import lab
from core import PORTS, utc, require
from project import Project


def pressure():
    rows = Path('/proc/pressure/memory').read_text().splitlines()
    return float(rows[-1].split()[1].partition('=')[-1])


def usage():
    return {row.split()[0].rstrip(':'): int(row.split()[1]) // 1024 for row in
            Path('/proc/meminfo').read_text().splitlines() if row.endswith('kB')}


def current_groups(mode):
    groups = {}
    project = Project(mode).existing(modifying=False)
    for name, c in project.containers().items():
        directory = Path("/sys/fs/cgroup/system.slice") / f"docker-{c['Id']}.scope"
        if directory.is_dir():
            groups[name] = directory
    return lab.guard(project), groups


def monitor(args):
    # Read cgroup v2 directly, refreshing IDs only when a container disappears.
    target, groups = current_groups(args.mode)
    require(groups, "No project cgroups found")
    services = sorted(groups)
    refresh_after = 0
    report = csv.writer(sys.stdout, lineterminator="\n")
    report.writerow(["UTC", "lab", "guest_active_MiB", "guest_available_MiB", "swap_MiB", "memory_stall_10s_pct",
                     "disk_used_MiB", *(name + "_MiB" for name in services)])
    end = time.monotonic() + args.seconds
    while time.monotonic() < end:
        m = usage()
        if (time.monotonic() >= refresh_after
                and any(s not in groups or not groups[s].is_dir() for s in services)):
            current, groups = current_groups(args.mode)
            require(current == target, "Lab changed during resource sampling")
            refresh_after = time.monotonic() + 30
        values = []
        for name in services:
            try:
                values.append(int((groups[name] / 'memory.current').read_text()) // (1024 * 1024))
            except (KeyError, FileNotFoundError):
                values.append("")  # A stopped service has no measured usage.
        report.writerow([utc(), target, m["MemTotal"] - m["MemAvailable"], m["MemAvailable"],
                         m["SwapTotal"] - m["SwapFree"], pressure(), shutil.disk_usage("/").used // 1048576, *values])
        sys.stdout.flush()
        time.sleep(args.interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=PORTS, default="deploy")
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--interval", type=int, default=5)
    options = parser.parse_args()
    require(1 <= options.seconds <= 21600 and 1 <= options.interval <= 300, "Out of range")
    monitor(options)
