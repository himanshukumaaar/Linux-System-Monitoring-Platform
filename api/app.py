"""
api/app.py
==========
FastAPI REST server exposing system metrics as structured JSON.

Endpoints:
    GET /health                       — system health status
    GET /metrics/system               — CPU, memory, disk summary
    GET /metrics/processes            — full process list
    GET /metrics/top?limit=5&sort=cpu — top N processes
    GET /metrics/cpu                  — CPU detail (per-core)
    GET /metrics/memory               — memory + swap detail
    GET /metrics/disk                 — all mount points
    GET /metrics/prometheus           — Prometheus text format (bonus)

Run:
    uvicorn api.app:app --host 0.0.0.0 --port 8000 --reload

Or from project root:
    python -m uvicorn api.app:app --host 0.0.0.0 --port 8000
"""

import os
import sys
import time
from typing import Dict, List, Optional

# ── Ensure project root on sys.path ──────────────────────────────────────────
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from core.cpu     import get_cpu_usage, get_cpu_info, get_load_average, get_core_count
from core.memory  import get_memory_usage, get_swap_usage
from core.disk    import get_disk_space
from core.process import get_top_processes, get_process_counts
from utils.logger import SysmonLogger


# ─────────────────────────────────────────────
#  App bootstrap
# ─────────────────────────────────────────────

app = FastAPI(
    title="system-monitor API",
    description=(
        "A lightweight, /proc-based Linux System Monitoring REST API. "
        "All metrics are read directly from the Linux kernel's virtual filesystem."
    ),
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# Allow cross-origin requests (for browser dashboards / Grafana integration)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

# Module-level logger (writes to logs/system.log)
_logger = SysmonLogger()

# Track server start time for uptime calculation
_START_TIME = time.time()


# ─────────────────────────────────────────────
#  Response models (Pydantic)
# ─────────────────────────────────────────────

class ProcessInfo(BaseModel):
    pid:     int
    name:    str
    user:    str
    cpu:     float   # CPU usage %
    memory:  float   # RSS in MB
    virt_mb: float
    threads: int
    state:   str
    cmdline: str


class DiskMount(BaseModel):
    mount:     str
    total_gb:  float
    used_gb:   float
    free_gb:   float
    usage_pct: float


class MemoryInfo(BaseModel):
    total_mb:     float
    used_mb:      float
    free_mb:      float
    available_mb: float
    cached_mb:    float
    buffers_mb:   float
    usage_pct:    float


class SwapInfo(BaseModel):
    total_mb:  float
    used_mb:   float
    free_mb:   float
    usage_pct: float


class CpuInfo(BaseModel):
    total:    float
    per_core: Dict[str, float]
    model:    str
    cores:    int
    mhz:      str
    load_1m:  float
    load_5m:  float
    load_15m: float


class SystemMetrics(BaseModel):
    cpu:    float         # overall CPU %
    memory: float         # RAM usage %
    disk:   DiskMount     # most-used mount


class HealthStatus(BaseModel):
    status:        str    # "ok" | "warning" | "critical"
    uptime_sec:    float
    cpu_pct:       float
    memory_pct:    float
    disk_pct:      float
    process_count: int
    alerts:        List[str]
    timestamp:     float


# ─────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────

def _safe_read(func, *args, **kwargs):
    """
    Execute *func* and return its result; raise HTTP 503 on any exception.
    Shields the API from transient /proc read errors.
    """
    try:
        return func(*args, **kwargs)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Metric collection error: {str(exc)}"
        )


def _proc_to_model(p: Dict) -> ProcessInfo:
    return ProcessInfo(
        pid     = p["pid"],
        name    = p["name"],
        user    = p["user"],
        cpu     = p["cpu_pct"],
        memory  = p["mem_mb"],
        virt_mb = p["virt_mb"],
        threads = p["threads"],
        state   = p["state"],
        cmdline = p.get("cmdline", ""),
    )


# ─────────────────────────────────────────────
#  Startup / shutdown
# ─────────────────────────────────────────────

@app.on_event("startup")
async def _startup():
    """Warm up the CPU delta cache on server start (avoids 0% on first call)."""
    _safe_read(get_cpu_usage, 0.3)
    _safe_read(get_top_processes, "cpu", 5)
    _logger._log.info("system-monitor API started")


@app.on_event("shutdown")
async def _shutdown():
    _logger._log.info("system-monitor API stopped")


# ─────────────────────────────────────────────
#  Endpoints
# ─────────────────────────────────────────────

@app.get("/health", response_model=HealthStatus, tags=["Health"])
async def health_check():
    """
    System health endpoint.

    Returns an aggregate health status based on threshold rules:
    - ok       : CPU < 80%, MEM < 85%, DISK < 90%
    - warning  : any metric between threshold and critical
    - critical : CPU > 90%, MEM > 95%, or DISK > 95%
    """
    cpu_data   = _safe_read(get_cpu_usage, 0.25)
    mem_data   = _safe_read(get_memory_usage)
    disk_data  = _safe_read(get_disk_space)
    proc_count = _safe_read(get_process_counts)

    cpu_pct  = cpu_data.get("total", 0.0)
    mem_pct  = mem_data.get("usage_pct", 0.0)
    disk_pct = max((d["usage_pct"] for d in disk_data), default=0.0)

    alerts = _logger.check_thresholds(cpu_pct=cpu_pct, mem_pct=mem_pct,
                                      disk_pct=disk_pct)

    if cpu_pct > 90 or mem_pct > 95 or disk_pct > 95:
        status = "critical"
    elif alerts:
        status = "warning"
    else:
        status = "ok"

    return HealthStatus(
        status        = status,
        uptime_sec    = round(time.time() - _START_TIME, 1),
        cpu_pct       = cpu_pct,
        memory_pct    = mem_pct,
        disk_pct      = disk_pct,
        process_count = proc_count.get("total", 0),
        alerts        = alerts,
        timestamp     = time.time(),
    )


@app.get("/metrics/system", response_model=SystemMetrics, tags=["Metrics"])
async def system_metrics():
    """
    Aggregate system snapshot — CPU %, memory %, and most-used disk mount.

    Example response:
        {
          "cpu": 38.4,
          "memory": 62.1,
          "disk": { "mount": "/", "total_gb": 500.0, "used_gb": 210.0,
                    "free_gb": 290.0, "usage_pct": 42.0 }
        }
    """
    cpu_data  = _safe_read(get_cpu_usage, 0.25)
    mem_data  = _safe_read(get_memory_usage)
    disk_data = _safe_read(get_disk_space)

    # Log snapshot to file
    cpu_pct  = cpu_data.get("total", 0.0)
    mem_pct  = mem_data.get("usage_pct", 0.0)
    disk_pct = max((d["usage_pct"] for d in disk_data), default=0.0)
    _logger.snapshot(cpu_pct=cpu_pct, mem_pct=mem_pct, disk_pct=disk_pct,
                     label="API_SNAPSHOT")

    disk_worst = (max(disk_data, key=lambda d: d["usage_pct"])
                  if disk_data else
                  {"mount": "/", "total_gb": 0, "used_gb": 0,
                   "free_gb": 0, "usage_pct": 0})

    return SystemMetrics(
        cpu    = cpu_pct,
        memory = mem_pct,
        disk   = DiskMount(**disk_worst),
    )


@app.get("/metrics/cpu", response_model=CpuInfo, tags=["Metrics"])
async def cpu_metrics():
    """
    Detailed CPU metrics: overall %, per-core, model info, load averages.
    """
    usage = _safe_read(get_cpu_usage, 0.25)
    info  = _safe_read(get_cpu_info)
    load  = _safe_read(get_load_average)

    per_core = {k: v for k, v in usage.items() if k.startswith("core_")}

    return CpuInfo(
        total    = usage.get("total", 0.0),
        per_core = per_core,
        model    = info.get("model", "Unknown"),
        cores    = int(info.get("cores", "0")),
        mhz      = info.get("mhz", "0"),
        load_1m  = load[0],
        load_5m  = load[1],
        load_15m = load[2],
    )


@app.get("/metrics/memory", tags=["Metrics"])
async def memory_metrics():
    """
    Detailed RAM and swap statistics from /proc/meminfo.
    """
    mem  = _safe_read(get_memory_usage)
    swap = _safe_read(get_swap_usage)
    return {"ram": mem, "swap": swap}


@app.get("/metrics/disk", tags=["Metrics"])
async def disk_metrics():
    """
    Disk space per mount point, derived via os.statvfs().
    """
    disks = _safe_read(get_disk_space)
    return {"mounts": disks, "count": len(disks)}


@app.get("/metrics/processes", response_model=List[ProcessInfo], tags=["Metrics"])
async def all_processes(
    sort: str = Query(default="cpu",  description="Sort field: cpu|mem|pid|name"),
    limit: int = Query(default=20,    description="Max processes returned", ge=1, le=200),
):
    """
    Full process list sorted by the chosen field.

    Returns up to *limit* processes (default 20, max 200).
    """
    valid_sorts = {"cpu", "mem", "pid", "name"}
    if sort not in valid_sorts:
        raise HTTPException(status_code=422,
                            detail=f"sort must be one of {valid_sorts}")

    procs = _safe_read(get_top_processes, sort, limit)
    return [_proc_to_model(p) for p in procs]


@app.get("/metrics/top", response_model=List[ProcessInfo], tags=["Metrics"])
async def top_processes(
    limit: int = Query(default=5, description="Number of processes", ge=1, le=50),
    sort:  str = Query(default="cpu", description="Sort field: cpu|mem|pid|name"),
):
    """
    Top N processes.

    Example:
        GET /metrics/top?limit=5&sort=mem

    Returns:
        [
          { "pid": 1234, "name": "firefox", "cpu": 12.4,
            "memory": 512.3, "state": "S", ... }
        ]
    """
    valid_sorts = {"cpu", "mem", "pid", "name"}
    if sort not in valid_sorts:
        raise HTTPException(status_code=422,
                            detail=f"sort must be one of {valid_sorts}")

    procs = _safe_read(get_top_processes, sort, limit)
    return [_proc_to_model(p) for p in procs]


# ─────────────────────────────────────────────
#  BONUS: Prometheus text-format metrics
# ─────────────────────────────────────────────

@app.get("/metrics/prometheus", response_class=PlainTextResponse, tags=["Bonus"])
async def prometheus_metrics():
    """
    Export metrics in Prometheus text format (OpenMetrics compatible).
    Drop-in compatible with Prometheus scraping without node_exporter.

    Add to prometheus.yml:
        - job_name: 'system-monitor'
          static_configs:
            - targets: ['localhost:8000']
          metrics_path: '/metrics/prometheus'
    """
    cpu_data  = _safe_read(get_cpu_usage, 0.25)
    mem_data  = _safe_read(get_memory_usage)
    swap_data = _safe_read(get_swap_usage)
    disk_data = _safe_read(get_disk_space)
    load      = _safe_read(get_load_average)

    lines: List[str] = []

    # ── CPU ──────────────────────────────────────────────────────────────
    lines.append("# HELP sysmon_cpu_usage_percent CPU utilisation percentage")
    lines.append("# TYPE sysmon_cpu_usage_percent gauge")
    lines.append(f'sysmon_cpu_usage_percent{{core="total"}} {cpu_data.get("total", 0.0)}')
    for key, val in cpu_data.items():
        if key.startswith("core_"):
            core_id = key.split("_")[1]
            lines.append(f'sysmon_cpu_usage_percent{{core="{core_id}"}} {val}')

    # ── Load average ─────────────────────────────────────────────────────
    lines.append("# HELP sysmon_load_average System load average")
    lines.append("# TYPE sysmon_load_average gauge")
    lines.append(f'sysmon_load_average{{interval="1m"}}  {load[0]}')
    lines.append(f'sysmon_load_average{{interval="5m"}}  {load[1]}')
    lines.append(f'sysmon_load_average{{interval="15m"}} {load[2]}')

    # ── Memory ───────────────────────────────────────────────────────────
    lines.append("# HELP sysmon_memory_mb Memory usage in megabytes")
    lines.append("# TYPE sysmon_memory_mb gauge")
    for field in ("total_mb", "used_mb", "free_mb", "available_mb",
                  "cached_mb", "buffers_mb"):
        lines.append(f'sysmon_memory_mb{{field="{field}"}} {mem_data.get(field, 0)}')
    lines.append("# HELP sysmon_memory_usage_percent RAM usage percent")
    lines.append("# TYPE sysmon_memory_usage_percent gauge")
    lines.append(f'sysmon_memory_usage_percent {mem_data.get("usage_pct", 0.0)}')

    # ── Swap ─────────────────────────────────────────────────────────────
    lines.append("# HELP sysmon_swap_usage_percent Swap usage percent")
    lines.append("# TYPE sysmon_swap_usage_percent gauge")
    lines.append(f'sysmon_swap_usage_percent {swap_data.get("usage_pct", 0.0)}')

    # ── Disk ─────────────────────────────────────────────────────────────
    lines.append("# HELP sysmon_disk_usage_percent Disk usage per mount point")
    lines.append("# TYPE sysmon_disk_usage_percent gauge")
    for d in disk_data:
        mp = d["mount"].replace('"', '\\"')
        lines.append(f'sysmon_disk_usage_percent{{mount="{mp}"}} {d["usage_pct"]}')

    lines.append("# HELP sysmon_disk_total_gb Disk total size GB")
    lines.append("# TYPE sysmon_disk_total_gb gauge")
    for d in disk_data:
        mp = d["mount"].replace('"', '\\"')
        lines.append(f'sysmon_disk_total_gb{{mount="{mp}"}} {d["total_gb"]}')

    # ── EOF marker (Prometheus requirement) ──────────────────────────────
    lines.append("# EOF")

    return "\n".join(lines) + "\n"
