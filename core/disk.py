"""
core/disk.py
============
Disk space and I/O throughput metrics.

Space: os.statvfs() — a direct POSIX syscall, no subprocess needed.
I/O:   /proc/diskstats — cumulative sector counters (delta-based, like CPU).

/proc/diskstats field layout (after device name):
    [0] reads_completed
    [1] reads_merged
    [2] sectors_read
    [3] read_ms
    [4] writes_completed
    [5] writes_merged
    [6] sectors_written
    [7] write_ms
    [8] io_in_progress
    [9] io_ms             ← used for utilisation %
   [10] weighted_io_ms
"""

import os
import time
from typing import Dict, List, Optional

# ── Constants ──────────────────────────────────────────────────────────────────
# The kernel always reports sectors as 512 bytes in /proc/diskstats
_SECTOR_BYTES = 512

# Device name prefixes we call "real" disks (skip loop, ram, dm, etc.)
_REAL_PREFIXES = ("sd", "hd", "nvme", "vd", "xvd", "mmcblk")

# Virtual filesystems to skip when enumerating mount points
_VIRTUAL_FS = frozenset({
    "sysfs", "proc", "devtmpfs", "devpts", "tmpfs", "cgroup",
    "cgroup2", "pstore", "bpf", "tracefs", "securityfs", "fusectl",
    "hugetlbfs", "mqueue", "debugfs", "configfs", "autofs",
    "rpc_pipefs", "efivarfs", "squashfs",
})


# ─────────────────────────────────────────────
#  /proc/diskstats helpers
# ─────────────────────────────────────────────

def _is_real_device(name: str) -> bool:
    """Return True for physical/virtual block devices; skip partitions & loops."""
    if not any(name.startswith(p) for p in _REAL_PREFIXES):
        return False
    # Skip numbered partitions (sda1, sda2...) but keep nvme0n1, mmcblk0
    if name[-1].isdigit():
        if name.startswith("nvme") or name.startswith("mmcblk"):
            # nvmeXnY is a raw device; nvmeXnYpZ is a partition — skip pZ
            return "p" not in name.split("n")[-1]
        return False
    return True


def _parse_diskstats() -> Dict[str, List[int]]:
    """
    Parse /proc/diskstats for all real block devices.
    Returns { device_name: [field_0, ..., field_10] }
    """
    stats: Dict[str, List[int]] = {}
    try:
        with open("/proc/diskstats", "r") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 14:
                    continue
                name = parts[2]
                if _is_real_device(name):
                    stats[name] = [int(x) for x in parts[3:14]]
    except OSError:
        pass
    return stats


# ─────────────────────────────────────────────
#  Mount point discovery
# ─────────────────────────────────────────────

def _discover_mounts() -> List[str]:
    """
    Read /proc/mounts; return non-virtual mount point paths.
    Falls back to ["/"] if /proc/mounts is unavailable.
    """
    mounts: List[str] = []
    seen: set = set()
    try:
        with open("/proc/mounts", "r") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                fstype = parts[2]
                mount  = parts[1]
                if fstype not in _VIRTUAL_FS and mount not in seen:
                    mounts.append(mount)
                    seen.add(mount)
    except OSError:
        mounts = ["/"]
    return mounts


# ─────────────────────────────────────────────
#  Public API — disk space
# ─────────────────────────────────────────────

def get_disk_space(mount_points: Optional[List[str]] = None) -> List[Dict]:
    """
    Return disk space statistics for each mounted real filesystem.

    Uses os.statvfs() — a direct POSIX syscall, faster than calling df(1).

    Returns list of dicts:
        { mount, total_gb, used_gb, free_gb, usage_pct }
    """
    if mount_points is None:
        mount_points = _discover_mounts()

    results: List[Dict] = []
    for mp in mount_points:
        try:
            st = os.statvfs(mp)
        except (PermissionError, FileNotFoundError, OSError):
            continue

        bs    = st.f_frsize                     # fundamental block size
        total = st.f_blocks * bs
        free  = st.f_bavail * bs                # available to non-root users
        used  = total - (st.f_bfree * bs)       # used by everyone

        if total == 0:
            continue

        results.append({
            "mount":     mp,
            "total_gb":  round(total / 1024**3, 2),
            "used_gb":   round(used  / 1024**3, 2),
            "free_gb":   round(free  / 1024**3, 2),
            "usage_pct": round(used / total * 100, 2),
        })

    return results


# ─────────────────────────────────────────────
#  Public API — disk I/O
# ─────────────────────────────────────────────

def get_disk_io(interval: float = 0.5) -> Dict[str, Dict[str, float]]:
    """
    Measure disk read/write throughput (KB/s) and utilisation over *interval*
    seconds by taking two /proc/diskstats snapshots and computing the delta.

    Returns:
        {
            "sda": { "read_kbs": float, "write_kbs": float, "util_pct": float },
            ...
        }
    """
    snap1 = _parse_diskstats()
    time.sleep(interval)
    snap2 = _parse_diskstats()

    result: Dict[str, Dict[str, float]] = {}
    for dev, s2 in snap2.items():
        if dev not in snap1:
            continue
        s1 = snap1[dev]

        d_read_sec  = s2[2] - s1[2]   # delta sectors read
        d_write_sec = s2[6] - s1[6]   # delta sectors written
        d_io_ms     = s2[9] - s1[9]   # delta io_ms

        read_kbs  = round((d_read_sec  * _SECTOR_BYTES) / 1024 / interval, 2)
        write_kbs = round((d_write_sec * _SECTOR_BYTES) / 1024 / interval, 2)
        util_pct  = round(min((d_io_ms / 1000 / interval) * 100.0, 100.0), 2)

        result[dev] = {
            "read_kbs":  read_kbs,
            "write_kbs": write_kbs,
            "util_pct":  util_pct,
        }

    return result


def get_disk_summary() -> Dict:
    """
    Return the most-used mount point stats as a flat dict.
    Used by the REST /metrics/system endpoint.
    """
    disks = get_disk_space()
    if not disks:
        return {"mount": "/", "total_gb": 0, "used_gb": 0,
                "free_gb": 0, "usage_pct": 0}
    # Return the mount with the highest usage percentage
    return max(disks, key=lambda d: d["usage_pct"])
