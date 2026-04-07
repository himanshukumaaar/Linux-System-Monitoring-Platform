"""
core/cpu.py
============
CPU metrics collected directly from /proc/stat, /proc/cpuinfo, /proc/loadavg.

Delta-based design
------------------
/proc/stat exposes cumulative tick counters since boot. A single read is
meaningless — the real usage is derived from the *delta* between two reads:

    cpu_pct = (1 - Δidle / Δtotal) × 100

where Δidle  = (idle₂ + iowait₂) − (idle₁ + iowait₁)
      Δtotal = Σticks₂ − Σticks₁

This is identical to the methodology used by top, htop, and vmstat.

Stateful design
---------------
`_prev_stats` caches the last /proc/stat snapshot so the dashboard and API
can call `get_cpu_usage()` repeatedly without needing an explicit sleep.
On the very first call the function takes a 0.25s blocking sample instead.
"""

import time
import os
from typing import Dict, List, Tuple, Optional


# ── Module-level state (one snapshot per CPU line) ────────────────────────────
# Maps cpu-line-key ('cpu', 'cpu0', ...) → (timestamp, tick_list)
_prev_stats: Dict[str, Tuple[float, List[int]]] = {}


# ─────────────────────────────────────────────
#  /proc/stat parsing
# ─────────────────────────────────────────────

def _read_stat() -> Dict[str, List[int]]:
    """
    Parse /proc/stat and return every cpu-line as a list of integer ticks.

    Column order (kernel docs, fields 1-10 after the name):
        user, nice, system, idle, iowait, irq, softirq, steal, guest, guest_nice
    """
    result: Dict[str, List[int]] = {}
    try:
        with open("/proc/stat", "r") as fh:
            for line in fh:
                if not line.startswith("cpu"):
                    break
                parts = line.split()
                result[parts[0]] = [int(x) for x in parts[1:]]
    except OSError:
        pass
    return result


def _delta_pct(prev: List[int], curr: List[int]) -> float:
    """
    Calculate percentage CPU utilisation from two tick-count snapshots.

    idle  = ticks[3] (idle)  + ticks[4] (iowait)
    total = sum of all tick fields

    Usage = (1 - Δidle / Δtotal) × 100
    """
    # Guard: lists must have at least 5 fields
    if len(prev) < 5 or len(curr) < 5:
        return 0.0

    prev_idle  = prev[3] + prev[4]
    curr_idle  = curr[3] + curr[4]
    delta_idle  = curr_idle  - prev_idle
    delta_total = sum(curr)  - sum(prev)

    if delta_total == 0:
        return 0.0

    return round(max(0.0, (1.0 - delta_idle / delta_total) * 100.0), 2)


# ─────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────

def get_cpu_usage(sample_interval: float = 0.25) -> Dict[str, float]:
    """
    Return CPU utilisation (%) for the overall CPU and each core.

    On the first call (no cached snapshot) a blocking sample of
    *sample_interval* seconds is taken. Subsequent calls use the cached
    previous snapshot so the caller controls the effective measurement window
    (e.g. the dashboard refreshes every second — that IS the interval).

    Returns:
        {
            "total":  <float>,
            "core_0": <float>,
            "core_1": <float>,
            ...
        }
    """
    global _prev_stats

    curr_raw  = _read_stat()
    curr_time = time.monotonic()

    # If no previous snapshot exists, take a blocking sample
    if not _prev_stats:
        time.sleep(sample_interval)
        curr_raw  = _read_stat()
        curr_time = time.monotonic()
        # Use a fresh pair of reads with the sleep baked in
        prev_raw  = _read_stat()
        time.sleep(sample_interval)
        curr_raw  = _read_stat()
        curr_time = time.monotonic()
        result = {}
        for key, curr_ticks in curr_raw.items():
            prev_ticks = prev_raw.get(key, curr_ticks)
            label = "total" if key == "cpu" else f"core_{key[3:]}"
            result[label] = _delta_pct(prev_ticks, curr_ticks)
        _prev_stats = {k: (curr_time, v) for k, v in curr_raw.items()}
        return result

    # Normal path: diff against the cached snapshot
    result: Dict[str, float] = {}
    for key, curr_ticks in curr_raw.items():
        if key in _prev_stats:
            _, prev_ticks = _prev_stats[key]
        else:
            prev_ticks = curr_ticks   # brand-new core (unlikely but safe)

        label = "total" if key == "cpu" else f"core_{key[3:]}"
        result[label] = _delta_pct(prev_ticks, curr_ticks)

    # Update cache
    _prev_stats = {k: (curr_time, v) for k, v in curr_raw.items()}
    return result


def get_cpu_info() -> Dict[str, str]:
    """
    Read static CPU metadata from /proc/cpuinfo.

    Returns: { "model": str, "cores": str, "mhz": str }
    """
    info = {"model": "Unknown", "cores": "0", "mhz": "0"}
    core_count = 0
    try:
        with open("/proc/cpuinfo", "r") as fh:
            for line in fh:
                k, _, v = line.partition(":")
                k, v = k.strip(), v.strip()
                if k == "model name" and info["model"] == "Unknown":
                    info["model"] = v
                elif k == "cpu MHz":
                    info["mhz"] = v.split(".")[0]
                elif k == "processor":
                    core_count += 1
    except OSError:
        pass
    info["cores"] = str(core_count)
    return info


def get_load_average() -> Tuple[float, float, float]:
    """
    Read 1/5/15-minute load averages from /proc/loadavg.
    Returns (load1, load5, load15).
    """
    try:
        with open("/proc/loadavg", "r") as fh:
            parts = fh.read().split()
            return float(parts[0]), float(parts[1]), float(parts[2])
    except (OSError, IndexError, ValueError):
        return 0.0, 0.0, 0.0


def get_core_count() -> int:
    """Return number of logical CPU cores from /proc/cpuinfo."""
    count = 0
    try:
        with open("/proc/cpuinfo", "r") as fh:
            for line in fh:
                if line.startswith("processor"):
                    count += 1
    except OSError:
        pass
    return max(count, 1)
