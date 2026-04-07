"""
cpu.py — CPU Usage Monitor
Reads CPU statistics directly from /proc/stat to compute usage percentages.
Supports overall CPU usage and per-core breakdown.
"""

import time
from typing import Dict, List, Tuple


# ─────────────────────────────────────────────
#  Low-level /proc/stat reader
# ─────────────────────────────────────────────

def _read_stat() -> Dict[str, List[int]]:
    """
    Parse /proc/stat and return a dict of CPU-line → list of tick values.
    Example key: 'cpu', 'cpu0', 'cpu1', …
    """
    stats: Dict[str, List[int]] = {}
    with open("/proc/stat", "r") as fh:
        for line in fh:
            if not line.startswith("cpu"):
                break
            parts = line.split()
            # parts[0] = 'cpu' | 'cpu0' | …
            # parts[1:] = user, nice, system, idle, iowait, irq, softirq, steal, …
            stats[parts[0]] = [int(x) for x in parts[1:]]
    return stats


def _compute_usage(prev: List[int], curr: List[int]) -> float:
    """
    Compute percentage CPU usage between two /proc/stat snapshots.

    Fields (kernel doc):
        0: user   1: nice   2: system   3: idle   4: iowait
        5: irq    6: softirq  7: steal  8: guest  9: guest_nice
    """
    # Total time between snapshots
    prev_idle = prev[3] + prev[4]          # idle + iowait
    curr_idle = curr[3] + curr[4]

    prev_total = sum(prev)
    curr_total = sum(curr)

    delta_idle  = curr_idle  - prev_idle
    delta_total = curr_total - prev_total

    if delta_total == 0:
        return 0.0

    usage = (1.0 - delta_idle / delta_total) * 100.0
    return round(usage, 2)


# ─────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────

def get_cpu_usage(interval: float = 0.5) -> Dict[str, float]:
    """
    Measure CPU usage over *interval* seconds.

    Returns a dict:
        {
            'total':  <float %>,
            'core_0': <float %>,
            'core_1': <float %>,
            …
        }
    """
    snap1 = _read_stat()
    time.sleep(interval)
    snap2 = _read_stat()

    result: Dict[str, float] = {}

    # Overall CPU
    if "cpu" in snap1 and "cpu" in snap2:
        result["total"] = _compute_usage(snap1["cpu"], snap2["cpu"])

    # Per-core
    core_idx = 0
    while True:
        key = f"cpu{core_idx}"
        if key not in snap1:
            break
        result[f"core_{core_idx}"] = _compute_usage(snap1[key], snap2[key])
        core_idx += 1

    return result


def get_cpu_info() -> Dict[str, str]:
    """
    Read basic CPU info from /proc/cpuinfo.
    Returns model name, core count, and clock speed.
    """
    info: Dict[str, str] = {"model": "Unknown", "cores": "0", "mhz": "0"}
    core_count = 0

    try:
        with open("/proc/cpuinfo", "r") as fh:
            for line in fh:
                key, _, val = line.partition(":")
                key = key.strip()
                val = val.strip()
                if key == "model name" and info["model"] == "Unknown":
                    info["model"] = val
                elif key == "cpu MHz":
                    info["mhz"] = val.split(".")[0]   # integer MHz
                elif key == "processor":
                    core_count += 1
    except FileNotFoundError:
        pass

    info["cores"] = str(core_count)
    return info


def get_load_average() -> Tuple[float, float, float]:
    """
    Read 1/5/15-minute load averages from /proc/loadavg.
    Returns a tuple: (load1, load5, load15)
    """
    try:
        with open("/proc/loadavg", "r") as fh:
            parts = fh.read().split()
            return (float(parts[0]), float(parts[1]), float(parts[2]))
    except (FileNotFoundError, IndexError, ValueError):
        return (0.0, 0.0, 0.0)
