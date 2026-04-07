"""
core/process.py
===============
Per-process metrics collected from /proc/[pid]/ files.

Delta-based CPU calculation
----------------------------
/proc/[pid]/stat fields 14+15 (utime + stime) are cumulative CPU ticks since
process start. To convert to a meaningful %, we track the delta across calls:

    process_cpu_pct = (Δ(utime+stime) / CLK_TCK) / elapsed_seconds × 100

This is the same method used by top(1) and htop.

Thread-safety
-------------
The tick cache (_proc_prev) is module-level. For production multi-threaded use,
wrap with a threading.Lock(). The current design is sufficient for single-threaded
CLI/dashboard use.
"""

import os
import time
from typing import Dict, List, Optional, Tuple

# ── Kernel constants ──────────────────────────────────────────────────────────
# Number of scheduler ticks per second (usually 100 on desktop Linux)
_CLK_TCK: int = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100

# ── Delta-based CPU cache ─────────────────────────────────────────────────────
# Maps PID → (timestamp, total_ticks)
_proc_prev: Dict[int, Tuple[float, int]] = {}

# ── UID → username cache ──────────────────────────────────────────────────────
_uid_name_cache: Dict[str, str] = {}


# ─────────────────────────────────────────────
#  /proc/[pid] readers
# ─────────────────────────────────────────────

def _read_stat(pid: int) -> Optional[List[str]]:
    """
    Parse /proc/[pid]/stat safely.

    The 'comm' field (process name) may contain spaces and is wrapped in
    parentheses. We split on ')' to handle this correctly.

    Returns a normalised list: [pid_str, comm, state, ppid, ...rest_fields...]
    Returns None if the process has exited.
    """
    try:
        with open(f"/proc/{pid}/stat", "r") as fh:
            raw = fh.read()
        # Split on ')': everything before '(' is pid, inside is comm
        left, _, right = raw.partition(")")
        pid_str = left.split()[0]
        comm    = left.split("(", 1)[1]
        return [pid_str, comm] + right.split()
    except (FileNotFoundError, PermissionError, ValueError, IndexError):
        return None


def _read_status(pid: int) -> Dict[str, str]:
    """
    Parse /proc/[pid]/status into a dict { key: value }.
    Keys of interest: Name, State, VmRSS, VmSize, Threads, Uid.
    Returns empty dict if the process has exited.
    """
    data: Dict[str, str] = {}
    try:
        with open(f"/proc/{pid}/status", "r") as fh:
            for line in fh:
                k, _, v = line.partition(":")
                data[k.strip()] = v.strip()
    except (FileNotFoundError, PermissionError):
        pass
    return data


def _read_cmdline(pid: int) -> str:
    """
    Read /proc/[pid]/cmdline (NUL-delimited argument list).
    Returns a space-joined string, truncated to 100 chars.
    """
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            raw = fh.read()
        return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()[:100]
    except (FileNotFoundError, PermissionError):
        return ""


def _uid_to_name(uid: str) -> str:
    """Resolve a numeric UID to username via /etc/passwd (cached)."""
    if uid in _uid_name_cache:
        return _uid_name_cache[uid]
    try:
        import pwd
        name = pwd.getpwuid(int(uid)).pw_name
    except (ImportError, KeyError, ValueError, OverflowError):
        name = uid
    _uid_name_cache[uid] = name
    return name


# ─────────────────────────────────────────────
#  PID enumeration
# ─────────────────────────────────────────────

def _all_pids() -> List[int]:
    """Return all numeric (PID) entries under /proc."""
    pids: List[int] = []
    try:
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                pids.append(int(entry))
    except FileNotFoundError:
        pass
    return pids


# ─────────────────────────────────────────────
#  Per-process info builder
# ─────────────────────────────────────────────

def _build_process_info(pid: int, now: float) -> Optional[Dict]:
    """
    Build a metrics dict for a single PID.

    CPU %:
        We compute (Δticks / CLK_TCK) / Δtime * 100
        where Δticks = utime + stime delta since last call,
        Δtime        = wall-clock seconds since last call.

    Returns None if the process disappeared mid-read (normal race condition).
    """
    global _proc_prev

    stat = _read_stat(pid)
    if stat is None:
        return None

    try:
        # stat indices after our normalisation:
        # [0]=pid [1]=comm [2]=state [3]=ppid ...
        # [13]=utime [14]=stime (0-indexed in normalised list)
        utime = int(stat[13])
        stime = int(stat[14])
    except (IndexError, ValueError):
        return None

    total_ticks = utime + stime

    # Delta-based CPU %
    if pid in _proc_prev:
        prev_time, prev_ticks = _proc_prev[pid]
        elapsed = now - prev_time
        if elapsed > 0:
            cpu_pct = round(
                ((total_ticks - prev_ticks) / _CLK_TCK) / elapsed * 100.0, 2
            )
        else:
            cpu_pct = 0.0
    else:
        cpu_pct = 0.0   # no previous snapshot yet

    # Cache this snapshot for the next call
    _proc_prev[pid] = (now, total_ticks)

    status = _read_status(pid)

    # Memory: VmRSS (resident set size) in kB from /proc/[pid]/status
    vm_rss_str = status.get("VmRSS", "0 kB").split()
    vm_rss_kb  = int(vm_rss_str[0]) if vm_rss_str else 0
    vm_size_str = status.get("VmSize", "0 kB").split()
    vm_size_kb  = int(vm_size_str[0]) if vm_size_str else 0

    uid  = status.get("Uid", "0 0 0 0").split()[0]
    user = _uid_to_name(uid)

    return {
        "pid":      pid,
        "name":     stat[1][:20],
        "state":    stat[2] if len(stat) > 2 else "?",
        "user":     user,
        "cpu_pct":  max(0.0, cpu_pct),
        "mem_mb":   round(vm_rss_kb  / 1024, 2),
        "virt_mb":  round(vm_size_kb / 1024, 2),
        "threads":  int(status.get("Threads", "1")),
        "cmdline":  _read_cmdline(pid),
    }


# ─────────────────────────────────────────────
#  Sorting helpers
# ─────────────────────────────────────────────

_SORT_KEYS = {
    "cpu":  lambda p: p["cpu_pct"],
    "mem":  lambda p: p["mem_mb"],
    "pid":  lambda p: p["pid"],
    "name": lambda p: p["name"].lower(),
}


# ─────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────

def get_top_processes(
    sort_by: str = "cpu",
    limit: int = 10,
    filter_name: Optional[str] = None,
) -> List[Dict]:
    """
    Return top *limit* processes sorted by *sort_by*.

    Args:
        sort_by     : one of 'cpu', 'mem', 'pid', 'name'
        limit       : max number of processes to return
        filter_name : optional substring filter on process name (case-insensitive)

    Returns:
        List of process dicts, ordered by *sort_by* descending
        (alphabetical ascending for 'name').
    """
    now  = time.monotonic()
    pids = _all_pids()

    procs: List[Dict] = []
    for pid in pids:
        info = _build_process_info(pid, now)
        if info is None:
            continue
        if filter_name and filter_name.lower() not in info["name"].lower():
            continue
        procs.append(info)

    key  = _SORT_KEYS.get(sort_by, _SORT_KEYS["cpu"])
    rev  = sort_by != "name"          # alphabetical = ascending
    procs.sort(key=key, reverse=rev)

    return procs[:limit]


def get_process_by_pid(pid: int) -> Optional[Dict]:
    """Return full metrics dict for a specific PID, or None if not found."""
    now  = time.monotonic()
    info = _build_process_info(pid, now)
    return info


def get_process_counts() -> Dict[str, int]:
    """
    Count all processes grouped by state character.

    States: R=running, S=sleeping, D=uninterruptible-sleep,
            Z=zombie, T=stopped, I=idle-kernel-thread
    """
    counts: Dict[str, int] = {"total": 0, "R": 0, "S": 0,
                               "D": 0, "Z": 0, "T": 0}
    for pid in _all_pids():
        stat = _read_stat(pid)
        if stat and len(stat) > 2:
            state = stat[2]
            counts["total"] += 1
            if state in counts:
                counts[state] += 1
    return counts
