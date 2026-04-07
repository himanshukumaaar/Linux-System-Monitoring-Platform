"""
memory.py — Memory Usage Monitor
Reads memory statistics directly from /proc/meminfo.
Provides total, used, free, cached, and swap metrics.
"""

from typing import Dict


# ─────────────────────────────────────────────
#  Low-level /proc/meminfo reader
# ─────────────────────────────────────────────

def _read_meminfo() -> Dict[str, int]:
    """
    Parse /proc/meminfo into a dict of field → value (in kB).
    Example: {'MemTotal': 16384000, 'MemFree': 4096000, …}
    """
    info: Dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r") as fh:
            for line in fh:
                parts = line.split()
                # Strip trailing 'kB' unit if present
                key   = parts[0].rstrip(":")
                value = int(parts[1]) if len(parts) >= 2 else 0
                info[key] = value
    except FileNotFoundError:
        pass
    return info


# ─────────────────────────────────────────────
#  Unit helpers
# ─────────────────────────────────────────────

def _kb_to_mb(kb: int) -> float:
    return round(kb / 1024, 2)


def _kb_to_gb(kb: int) -> float:
    return round(kb / (1024 * 1024), 2)


def _pct(part: int, total: int) -> float:
    if total == 0:
        return 0.0
    return round((part / total) * 100, 2)


# ─────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────

def get_memory_usage() -> Dict[str, float]:
    """
    Compute RAM usage from /proc/meminfo.

    Linux kernel ≥ 3.14 exposes 'MemAvailable' which accounts for
    reclaimable cache/buffers. We prefer that over MemFree.

    Returns (all values in MB):
        total, used, free, available, cached, buffers, usage_pct
    """
    raw = _read_meminfo()

    total     = raw.get("MemTotal",     0)
    free      = raw.get("MemFree",      0)
    available = raw.get("MemAvailable", free)   # fallback to MemFree
    cached    = raw.get("Cached",       0)
    buffers   = raw.get("Buffers",      0)
    s_reclm   = raw.get("SReclaimable", 0)      # reclaimable slab

    # "Used" memory = Total − Available (most accurate human metric)
    used = total - available

    return {
        "total_mb":     _kb_to_mb(total),
        "used_mb":      _kb_to_mb(used),
        "free_mb":      _kb_to_mb(free),
        "available_mb": _kb_to_mb(available),
        "cached_mb":    _kb_to_mb(cached + s_reclm),
        "buffers_mb":   _kb_to_mb(buffers),
        "usage_pct":    _pct(used, total),
        # GB variants for large systems
        "total_gb":     _kb_to_gb(total),
        "used_gb":      _kb_to_gb(used),
    }


def get_swap_usage() -> Dict[str, float]:
    """
    Compute Swap usage from /proc/meminfo.

    Returns (all values in MB):
        total, used, free, usage_pct
    """
    raw = _read_meminfo()

    total = raw.get("SwapTotal", 0)
    free  = raw.get("SwapFree",  0)
    used  = total - free

    return {
        "total_mb":  _kb_to_mb(total),
        "used_mb":   _kb_to_mb(used),
        "free_mb":   _kb_to_mb(free),
        "usage_pct": _pct(used, total),
    }


def get_memory_details() -> Dict[str, float]:
    """
    Extended memory breakdown: dirty pages, active/inactive, vmalloc, etc.
    Useful for debugging memory pressure.
    """
    raw = _read_meminfo()
    fields = [
        "Active", "Inactive", "Dirty", "Writeback",
        "AnonPages", "Mapped", "Shmem", "PageTables",
        "VmallocTotal", "VmallocUsed",
    ]
    return {k: _kb_to_mb(raw.get(k, 0)) for k in fields}
