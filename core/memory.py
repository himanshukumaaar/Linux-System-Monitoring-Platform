"""
core/memory.py
==============
Memory and swap metrics from /proc/meminfo.

/proc/meminfo is a flat key: value (kB) file.
We parse it once per call and derive the derived fields.

Key metrics:
    MemTotal     — physical RAM installed
    MemAvailable — kernel estimate of available memory without swapping
                   (introduced in kernel 3.14; more accurate than MemFree)
    Cached       — page cache (reclaimable under pressure)
    SReclaimable — reclaimable slab memory
    Buffers      — buffer cache
    SwapTotal / SwapFree — swap partition stats
"""

from typing import Dict


# ─────────────────────────────────────────────
#  /proc/meminfo parser
# ─────────────────────────────────────────────

def _parse_meminfo() -> Dict[str, int]:
    """
    Parse /proc/meminfo into {field_name: value_in_kB}.
    All values are in kibibytes as reported by the kernel.
    """
    data: Dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    key = parts[0].rstrip(":")
                    data[key] = int(parts[1])
    except OSError:
        pass
    return data


# ─────────────────────────────────────────────
#  Unit conversion helpers
# ─────────────────────────────────────────────

def _kb_to_mb(kb: int) -> float:
    return round(kb / 1024, 2)

def _kb_to_gb(kb: int) -> float:
    return round(kb / (1024 * 1024), 2)

def _pct(part: int, total: int) -> float:
    return round(part / total * 100, 2) if total > 0 else 0.0


# ─────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────

def get_memory_usage() -> Dict[str, float]:
    """
    Return RAM utilisation derived from /proc/meminfo.

    The "used" figure is computed as:
        used = MemTotal - MemAvailable

    This matches what tools like free(1) and htop report.
    It correctly excludes reclaimable page/slab cache from "used".

    Returns (all values in MB except usage_pct and *_gb):
        total_mb, used_mb, free_mb, available_mb,
        cached_mb, buffers_mb, usage_pct,
        total_gb, used_gb
    """
    raw = _parse_meminfo()

    total     = raw.get("MemTotal",     0)
    free      = raw.get("MemFree",      0)
    available = raw.get("MemAvailable", free)   # kernel ≥ 3.14; fallback MemFree
    cached    = raw.get("Cached",       0)
    buffers   = raw.get("Buffers",      0)
    s_reclm   = raw.get("SReclaimable", 0)

    used = max(0, total - available)

    return {
        "total_mb":     _kb_to_mb(total),
        "used_mb":      _kb_to_mb(used),
        "free_mb":      _kb_to_mb(free),
        "available_mb": _kb_to_mb(available),
        "cached_mb":    _kb_to_mb(cached + s_reclm),
        "buffers_mb":   _kb_to_mb(buffers),
        "usage_pct":    _pct(used, total),
        "total_gb":     _kb_to_gb(total),
        "used_gb":      _kb_to_gb(used),
    }


def get_swap_usage() -> Dict[str, float]:
    """
    Return swap utilisation derived from /proc/meminfo.
    Returns: total_mb, used_mb, free_mb, usage_pct
    """
    raw   = _parse_meminfo()
    total = raw.get("SwapTotal", 0)
    free  = raw.get("SwapFree",  0)
    used  = max(0, total - free)

    return {
        "total_mb":  _kb_to_mb(total),
        "used_mb":   _kb_to_mb(used),
        "free_mb":   _kb_to_mb(free),
        "usage_pct": _pct(used, total),
    }


def get_memory_summary() -> Dict[str, object]:
    """
    Convenience wrapper that combines RAM + swap into one dict,
    as consumed by the REST API /metrics/system endpoint.
    """
    mem  = get_memory_usage()
    swap = get_swap_usage()
    return {
        "ram":  mem,
        "swap": swap,
    }
