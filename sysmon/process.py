"""
process.py — Process Inspection Module
Reads process information directly from /proc/[pid]/ filesystem entries.
Supports listing top processes by CPU or memory usage with filtering.
"""

import os
import time
from typing import Dict, List, Optional

# ─────────────────────────────────────────────
#  Internal helpers
# ─────────────────────────────────────────────

# Ticks per second (usually 100 on Linux)
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100

# Uptime cached at module import (refreshed per call)
def _get_uptime() -> float:
    """Read system uptime in seconds from /proc/uptime."""
    try:
        with open("/proc/uptime", "r") as fh:
            return float(fh.read().split()[0])
    except (FileNotFoundError, IndexError, ValueError):
        return 1.0


def _read_proc_stat(pid: int) -> Optional[List[str]]:
    """
    Read /proc/[pid]/stat and return fields as a list.
    Returns None if the process no longer exists.
    """
    try:
        with open(f"/proc/{pid}/stat", "r") as fh:
            content = fh.read()
        # comm field may contain spaces and is wrapped in parentheses
        # e.g. "1234 (my proc) S 1 ..."
        # Split on ')' to safely handle comm with spaces
        left, _, right = content.partition(")")
        comm = left.split("(", 1)[1]          # name without parens
        fields = [left.split()[0], comm] + right.split()
        return fields
    except (FileNotFoundError, PermissionError, ValueError):
        return None


def _read_proc_status(pid: int) -> Dict[str, str]:
    """
    Parse /proc/[pid]/status into key→value dict.
    Keys include: Name, State, VmRSS, VmSize, Threads, Uid, etc.
    """
    info: Dict[str, str] = {}
    try:
        with open(f"/proc/{pid}/status", "r") as fh:
            for line in fh:
                key, _, val = line.partition(":")
                info[key.strip()] = val.strip()
    except (FileNotFoundError, PermissionError):
        pass
    return info


def _read_cmdline(pid: int) -> str:
    """Read /proc/[pid]/cmdline (NUL-separated args)."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            raw = fh.read()
        return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    except (FileNotFoundError, PermissionError):
        return ""


def _kb_to_mb(kb: int) -> float:
    return round(kb / 1024, 2)


# ─────────────────────────────────────────────
#  Core: enumerate all PIDs from /proc
# ─────────────────────────────────────────────

def _all_pids() -> List[int]:
    """Return all numeric entries under /proc (i.e., all live PIDs)."""
    pids: List[int] = []
    try:
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                pids.append(int(entry))
    except FileNotFoundError:
        pass
    return pids


# ─────────────────────────────────────────────
#  Process data builder
# ─────────────────────────────────────────────

def _build_process_info(pid: int, uptime: float) -> Optional[Dict]:
    """
    Build a full-detail dict for a single PID.
    Returns None if the process vanished mid-read (race condition).

    CPU % formula (standard):
        total_time  = utime + stime (ticks)
        start_time  = stat field 22 (ticks since boot)
        process_age = uptime - (start_time / CLK_TCK)
        cpu_pct     = (total_time / CLK_TCK) / process_age * 100
    """
    stat = _read_proc_stat(pid)
    if stat is None:
        return None

    status = _read_proc_status(pid)

    try:
        # stat field indices (after our custom split):
        # 0=pid, 1=comm, 2=state, 13=utime, 14=stime, 21=starttime
        utime      = int(stat[13])
        stime      = int(stat[14])
        start_tick = int(stat[21])
    except (IndexError, ValueError):
        return None

    total_ticks = utime + stime
    proc_seconds = uptime - (start_tick / _CLK_TCK)
    if proc_seconds <= 0:
        proc_seconds = 0.001

    cpu_pct = round((total_ticks / _CLK_TCK) / proc_seconds * 100, 2)

    # Memory: VmRSS from /proc/[pid]/status (in kB)
    vm_rss_kb  = int(status.get("VmRSS", "0 kB").split()[0]) if "VmRSS" in status else 0
    vm_size_kb = int(status.get("VmSize","0 kB").split()[0]) if "VmSize" in status else 0

    # Resolve username from UID
    uid = status.get("Uid", "0").split()[0]
    user = _uid_to_name(uid)

    return {
        "pid":      pid,
        "name":     stat[1][:20],          # truncate long names
        "state":    stat[2],
        "user":     user,
        "cpu_pct":  cpu_pct,
        "mem_mb":   _kb_to_mb(vm_rss_kb),
        "virt_mb":  _kb_to_mb(vm_size_kb),
        "threads":  int(status.get("Threads", "1")),
        "cmdline":  _read_cmdline(pid)[:80],
    }


# ─────────────────────────────────────────────
#  UID → username resolution (no pwd module dependency issue)
# ─────────────────────────────────────────────

_uid_cache: Dict[str, str] = {}

def _uid_to_name(uid: str) -> str:
    if uid in _uid_cache:
        return _uid_cache[uid]
    try:
        import pwd
        name = pwd.getpwuid(int(uid)).pw_name
    except (ImportError, KeyError, ValueError):
        name = uid
    _uid_cache[uid] = name
    return name


# ─────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────

def get_top_processes(
    sort_by: str = "cpu",
    limit: int = 10,
    filter_name: Optional[str] = None,
) -> List[Dict]:
    """
    Return the top *limit* processes sorted by 'cpu' or 'mem'.

    Args:
        sort_by     : 'cpu' or 'mem'
        limit       : number of processes to return (default 10)
        filter_name : optional substring filter on process name

    Returns:
        List of process dicts ordered by the chosen metric (descending).
    """
    uptime  = _get_uptime()
    pids    = _all_pids()
    procs   = []

    for pid in pids:
        info = _build_process_info(pid, uptime)
        if info is None:
            continue
        if filter_name and filter_name.lower() not in info["name"].lower():
            continue
        procs.append(info)

    sort_key = "cpu_pct" if sort_by == "cpu" else "mem_mb"
    procs.sort(key=lambda p: p[sort_key], reverse=True)

    return procs[:limit]


def get_process_by_pid(pid: int) -> Optional[Dict]:
    """
    Return full details for a specific PID.
    Returns None if the process does not exist.
    """
    uptime = _get_uptime()
    info = _build_process_info(pid, uptime)
    if info:
        info["cmdline"] = _read_cmdline(pid)   # full cmdline for single-process view
    return info


def get_process_count() -> Dict[str, int]:
    """
    Count processes grouped by state.
    States: R (running), S (sleeping), D (disk wait), Z (zombie), T (stopped)
    """
    counts: Dict[str, int] = {"R": 0, "S": 0, "D": 0, "Z": 0, "T": 0, "total": 0}
    for pid in _all_pids():
        stat = _read_proc_stat(pid)
        if stat and len(stat) > 2:
            state = stat[2]
            counts["total"] += 1
            if state in counts:
                counts[state] += 1
    return counts
