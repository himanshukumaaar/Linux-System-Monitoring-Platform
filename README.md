# system-monitor

> A **production-grade, modular Linux System Monitoring Platform** built on Python 3, the Linux `/proc` filesystem, `curses`, and **FastAPI**.  
> Mirrors `top`/`htop` for the TUI and `node_exporter` for the REST/Prometheus API.

---

## Architecture

```
system-monitor/
├── core/                   ← Low-level /proc metric collectors
│   ├── cpu.py              ← Delta-based CPU from /proc/stat
│   ├── memory.py           ← RAM + swap from /proc/meminfo
│   ├── disk.py             ← Space (statvfs) + I/O (/proc/diskstats)
│   └── process.py          ← Per-process CPU/mem from /proc/[pid]/
│
├── cli/
│   └── main.py             ← argparse CLI (pretty tabular output)
│
├── dashboard/
│   └── dashboard.py        ← curses real-time TUI (c/m/n/p/q keys)
│
├── api/
│   └── app.py              ← FastAPI REST + Prometheus export
│
├── utils/
│   └── logger.py           ← Rotating log, threshold alerts
│
├── scripts/
│   └── health_check.sh     ← Pure-Bash /proc reader + cron integration
│
├── logs/                   ← Auto-created log directory
├── requirements.txt
└── README.md
```

---

## How each module works

| Module | Data source | Key technique |
|---|---|---|
| `core/cpu.py` | `/proc/stat` | Two-snapshot **delta** → `(1 − Δidle/Δtotal) × 100` |
| `core/memory.py` | `/proc/meminfo` | `MemTotal − MemAvailable` = used (matches `free -m`) |
| `core/disk.py` | `os.statvfs()` + `/proc/diskstats` | POSIX syscall for space; delta sectors for I/O KB/s |
| `core/process.py` | `/proc/[pid]/stat`, `/proc/[pid]/status` | Delta `utime+stime` over wall-clock time for CPU% |
| `cli/main.py` | All `core/` | `argparse`, ANSI colour bars, watch mode |
| `dashboard/dashboard.py` | All `core/` | `curses.wrapper`, 1s refresh, keyboard input |
| `api/app.py` | All `core/` | `FastAPI` async endpoints, Pydantic models |
| `utils/logger.py` | Internal | `RotatingFileHandler`, threshold warnings |
| `scripts/health_check.sh` | `/proc/stat`, `/proc/meminfo`, `df` | Pure Bash delta CPU, exit 1 on alerts |

---

## Setup

### Requirements
- **Linux** (kernel ≥ 3.14 recommended — for `MemAvailable`)
- **Python ≥ 3.8**

### Install

```bash
cd /path/to/system-monitor

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install all dependencies
pip install -r requirements.txt
```

---

## Running

### 1. CLI Tool

```bash
# Show everything
python cli/main.py --all

# Individual metrics
python cli/main.py --cpu
python cli/main.py --memory
python cli/main.py --disk
python cli/main.py --process

# Top 5 sorted by memory, filter by name
python cli/main.py --process --top 5 --sort mem --filter python

# Live refresh every 2 seconds
python cli/main.py --all --watch 2

# Custom alert thresholds
python cli/main.py --all --cpu-threshold 70 --mem-threshold 80

# View last 30 log entries
python cli/main.py --log-tail 30

# Background periodic logging (every 60s)
python cli/main.py --log --log-interval 60
```

### 2. Interactive Dashboard (TUI)

```bash
python dashboard/dashboard.py
```

| Key | Action |
|-----|--------|
| `c` | Sort processes by CPU  (default) |
| `m` | Sort processes by memory |
| `n` | Sort processes by name |
| `p` | Sort processes by PID |
| `q` | Quit |

> Requires a terminal with at least 80×24 characters. Works in tmux, GNU screen, xterm, and most modern terminals.

### 3. REST API Server

```bash
# Standard launch
uvicorn api.app:app --host 0.0.0.0 --port 8000

# With auto-reload (development)
uvicorn api.app:app --host 0.0.0.0 --port 8000 --reload

# View interactive API docs
# → http://localhost:8000/docs    (Swagger UI)
# → http://localhost:8000/redoc   (ReDoc)
```

---

## REST API Reference

### `GET /health`
```json
{
  "status": "ok",
  "uptime_sec": 3621.4,
  "cpu_pct": 38.2,
  "memory_pct": 62.1,
  "disk_pct": 45.0,
  "process_count": 312,
  "alerts": [],
  "timestamp": 1718455321.42
}
```

### `GET /metrics/system`
```json
{
  "cpu": 38.2,
  "memory": 62.1,
  "disk": {
    "mount": "/",
    "total_gb": 500.0,
    "used_gb": 225.0,
    "free_gb": 275.0,
    "usage_pct": 45.0
  }
}
```

### `GET /metrics/cpu`
```json
{
  "total": 38.2,
  "per_core": { "core_0": 42.1, "core_1": 34.6, "core_2": 38.0 },
  "model": "Intel(R) Core(TM) i7-10700 @ 2.90GHz",
  "cores": 8,
  "mhz": "2900",
  "load_1m": 1.02,
  "load_5m": 0.87,
  "load_15m": 0.75
}
```

### `GET /metrics/top?limit=5&sort=cpu`
```json
[
  { "pid": 1842, "name": "firefox", "user": "alice",
    "cpu": 12.4, "memory": 512.3, "virt_mb": 3200.0,
    "threads": 32, "state": "S", "cmdline": "/usr/lib/firefox/firefox" }
]
```

### `GET /metrics/processes?sort=mem&limit=20`
Returns a full process list sorted by memory.

### `GET /metrics/disk`
```json
{
  "mounts": [
    { "mount": "/",     "total_gb": 500, "used_gb": 225, "free_gb": 275, "usage_pct": 45 },
    { "mount": "/home", "total_gb": 1000,"used_gb": 400, "free_gb": 600, "usage_pct": 40 }
  ],
  "count": 2
}
```

### `GET /metrics/prometheus`
Prometheus text format — compatible with `prometheus.yml` scraping:
```
# HELP sysmon_cpu_usage_percent CPU utilisation percentage
# TYPE sysmon_cpu_usage_percent gauge
sysmon_cpu_usage_percent{core="total"} 38.2
sysmon_cpu_usage_percent{core="0"} 42.1
...
sysmon_memory_usage_percent 62.1
sysmon_disk_usage_percent{mount="/"} 45.0
# EOF
```

**Prometheus config:**
```yaml
scrape_configs:
  - job_name: 'system-monitor'
    static_configs:
      - targets: ['localhost:8000']
    metrics_path: '/metrics/prometheus'
```

---

## Bash Automation

```bash
chmod +x scripts/health_check.sh

# Run manually
./scripts/health_check.sh

# Custom thresholds
./scripts/health_check.sh --cpu-threshold 70 --mem-threshold 80

# With desktop notifications (requires libnotify)
./scripts/health_check.sh --notify
```

**Exit codes:**
- `0` — all nominal
- `1` — at least one threshold exceeded (detected by cron/CI)

**Cron setup (every 5 minutes):**
```bash
crontab -e
# Add:
*/5 * * * * /path/to/scripts/health_check.sh >> /var/log/sysmon_health.log 2>&1
```

---

## CPU % Formula (technical reference)

The kernel exposes cumulative CPU tick counters in `/proc/stat` since boot.
The real utilisation is computed from the **delta** between two snapshots:

```
Δidle  = (idle₂  + iowait₂)  − (idle₁  + iowait₁)
Δtotal = Σ(all_ticks₂)       − Σ(all_ticks₁)

cpu_pct = (1 − Δidle / Δtotal) × 100
```

Per-process CPU (`core/process.py`) uses the same principle on `/proc/[pid]/stat`:
```
process_cpu_pct = (Δ(utime + stime) / CLK_TCK) / Δwall_clock × 100
```

This is **identical** to how `top(1)`, `htop`, and `vmstat` compute CPU usage.

---

## Log Files

| File | Contents |
|---|---|
| `logs/system.log` | Timestamped metric snapshots + threshold warnings |
| `logs/health_alerts.log` | Alert-only log from `health_check.sh` |

Log entry format:
```
2025-06-15T14:32:01 | INFO     | SNAPSHOT | CPU:  38.2% | MEM:  62.1% | DISK:  45.0%
2025-06-15T14:32:01 | WARNING  | ALERT | CPU 82.4% ≥ threshold 80.0%
```

Logs rotate at 5 MB × 5 backup files (25 MB total maximum).

---

## Extending the Platform

| Goal | Where |
|---|---|
| Add a new metric | New function in `core/` |
| Add a new API endpoint | `api/app.py` |
| Change alert thresholds | `utils/logger.py` `DEFAULT_THRESHOLDS` |
| Dashboard layout | `dashboard/dashboard.py` `_draw_*` functions |
| Add Slack/email alerts | Extend `log_alert()` in `health_check.sh` |
| Add Redis metric caching | Wrap `core/` calls in `api/app.py` with Redis TTL |

---

## License
MIT — free to use, modify, and distribute.
