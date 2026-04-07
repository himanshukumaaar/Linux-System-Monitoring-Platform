"""
disk.py — Disk Usage & I/O Monitor
Reads disk I/O statistics from /proc/diskstats and
space usage via the POSIX os.statvfs() syscall (no external commands).
"""

import os
import time
from typing import Dict, List, Optional


# ─────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────

# Sector size assumed by the kernel in /proc/diskstats
_SECTOR_BYTES = 512

# Device prefixes we care about (skip loop/ram/etc.)
_REAL_DEVICE_PREFIXES = ("sd", "hd", "nvme", "vd", "xvd", "mmcblk")


# ─────────────────────────────────────────────
#  /proc/diskstats reader
# ─────────────────────────────────────────────

def _parse_diskstats() -> Dict[str, Dict[str, int]]:
    """
    Parse /proc/diskstats.

    Field layout (kernel 4.18+, 0-indexed after name):
        0: reads_completed    1: reads_merged     2: sectors_read
        3: read_ms            4: writes_completed 5: writes_merged
        6: sectors_written    7: write_ms         8: io_in_progress
        9: io_ms             10: weighted_io_ms
    """
    stats: Dict[str, Dict[str, int]] = {}
    try:
        with open("/proc/diskstats", "r") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 14:
                    continue
                name = parts[2]
                # Only collect real block devices (not partitions sda1, sda2…)
                if not any(name.startswith(p) for p in _REAL_DEVICE_PREFIXES):
                    continue
                # Skip partitions (last char is digit after a non-digit)
                if name[-1].isdigit() and not name.startswith("nvme"):
                    continue
                stats[name] = {
                    "reads_completed":  int(parts[3]),
                    "reads_merged":     int(parts[4]),
                    "sectors_read":     int(parts[5]),
                    "read_ms":          int(parts[6]),
                    "writes_completed": int(parts[7]),
                    "writes_merged":    int(parts[8]),
                    "sectors_written":  int(parts[9]),
                    "write_ms":         int(parts[10]),
                    "io_in_progress":   int(parts[11]),
                    "io_ms":            int(parts[12]),
                }
    except FileNotFoundError:
        pass
    return stats


# ─────────────────────────────────────────────
#  Disk space via statvfs
# ─────────────────────────────────────────────

def _bytes_to_gb(b: int) -> float:
    return round(b / (1024 ** 3), 2)


def _pct(used: int, total: int) -> float:
    return round((used / total) * 100, 2) if total else 0.0


def get_disk_space(
    mount_points: Optional[List[str]] = None,
) -> List[Dict[str, object]]:
    """
    Return disk space info for the given mount points.
    Defaults to reading all mounted filesystems from /proc/mounts,
    filtering to real (non-virtual) filesystems.

    Returns a list of dicts per mount point:
        mount, device, fstype, total_gb, used_gb, free_gb, usage_pct
    """
    if mount_points is None:
        mount_points = _discover_mounts()

    results = []
    for mp in mount_points:
        try:
            st = os.statvfs(mp)
        except (PermissionError, FileNotFoundError, OSError):
            continue

        block_size = st.f_frsize
        total = st.f_blocks * block_size
        free  = st.f_bavail * block_size      # available to non-root
        used  = total - (st.f_bfree * block_size)

        results.append({
            "mount":     mp,
            "total_gb":  _bytes_to_gb(total),
            "used_gb":   _bytes_to_gb(used),
            "free_gb":   _bytes_to_gb(free),
            "usage_pct": _pct(used, total),
        })

    return results


def _discover_mounts() -> List[str]:
    """
    Read /proc/mounts and return paths for real (non-virtual) filesystems.
    """
    VIRTUAL_FS = {
        "sysfs", "proc", "devtmpfs", "devpts", "tmpfs",
        "cgroup", "cgroup2", "pstore", "bpf", "tracefs",
        "securityfs", "fusectl", "hugetlbfs", "mqueue",
        "debugfs", "configfs", "autofs", "rpc_pipefs",
    }
    mounts: List[str] = []
    try:
        with open("/proc/mounts", "r") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                fstype = parts[2]
                mount  = parts[1]
                if fstype not in VIRTUAL_FS and not mount.startswith("/sys"):
                    mounts.append(mount)
    except FileNotFoundError:
        mounts = ["/"]
    return mounts


# ─────────────────────────────────────────────
#  Disk I/O rate (bytes/sec over an interval)
# ─────────────────────────────────────────────

def get_disk_io(interval: float = 0.5) -> Dict[str, Dict[str, float]]:
    """
    Measure disk read/write throughput (KB/s) over *interval* seconds.

    Returns:
        { 'sda': {'read_kbs': 0.0, 'write_kbs': 0.0, 'util_pct': 0.0}, … }
    """
    snap1 = _parse_diskstats()
    time.sleep(interval)
    snap2 = _parse_diskstats()

    result: Dict[str, Dict[str, float]] = {}
    for dev, s2 in snap2.items():
        if dev not in snap1:
            continue
        s1 = snap1[dev]

        read_sectors  = s2["sectors_read"]     - s1["sectors_read"]
        write_sectors = s2["sectors_written"]  - s1["sectors_written"]
        io_ms_delta   = s2["io_ms"]            - s1["io_ms"]

        read_kbs  = round((read_sectors  * _SECTOR_BYTES) / 1024 / interval, 2)
        write_kbs = round((write_sectors * _SECTOR_BYTES) / 1024 / interval, 2)
        util_pct  = round((io_ms_delta / 1000 / interval) * 100, 2)

        result[dev] = {
            "read_kbs":  read_kbs,
            "write_kbs": write_kbs,
            "util_pct":  min(util_pct, 100.0),   # cap at 100%
        }

    return result
