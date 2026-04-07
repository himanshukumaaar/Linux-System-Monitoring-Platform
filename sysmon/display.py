"""
display.py — Terminal Display Engine
Handles all CLI rendering: colored output, tables, progress bars, dashboard.
Uses ANSI escape codes directly — no mandatory third-party dependencies.
Colorama is used only if available (for Windows compatibility).
"""

import os
import sys
import shutil
from typing import Dict, List, Optional

# ─────────────────────────────────────────────
#  ANSI color support
# ─────────────────────────────────────────────

try:
    from colorama import init as _colorama_init, Fore, Style, Back
    _colorama_init(autoreset=True)
    _HAS_COLORAMA = True
except ImportError:
    _HAS_COLORAMA = False

    # Fallback: raw ANSI codes (work on all modern Linux terminals)
    class _AnsiProxy:
        """Minimal ANSI escape code shim when colorama is absent."""
        def __getattr__(self, name: str) -> str:
            _MAP = {
                "RED":          "\033[91m",
                "GREEN":        "\033[92m",
                "YELLOW":       "\033[93m",
                "BLUE":         "\033[94m",
                "MAGENTA":      "\033[95m",
                "CYAN":         "\033[96m",
                "WHITE":        "\033[97m",
                "LIGHTBLACK_EX":"\033[90m",
                "RESET_ALL":    "\033[0m",
                "BRIGHT":       "\033[1m",
                "DIM":          "\033[2m",
            }
            return _MAP.get(name, "")

    class _StyleProxy(_AnsiProxy):
        pass

    Fore  = _AnsiProxy()
    Style = _StyleProxy()
    Back  = _AnsiProxy()


# ─────────────────────────────────────────────
#  Terminal geometry
# ─────────────────────────────────────────────

def _term_width() -> int:
    return shutil.get_terminal_size(fallback=(100, 24)).columns


# ─────────────────────────────────────────────
#  Low-level primitives
# ─────────────────────────────────────────────

def _c(text: str, color: str, bold: bool = False) -> str:
    """Wrap *text* in the given Fore color attribute + optional bold."""
    prefix = (Style.BRIGHT if bold else "") + getattr(Fore, color.upper(), "")
    return f"{prefix}{text}{Style.RESET_ALL}"


def _bar(pct: float, width: int = 20) -> str:
    """
    Render a filled ASCII progress bar.
    Color: green < 60%, yellow < 80%, red ≥ 80%.
    """
    filled = int(min(pct, 100) / 100 * width)
    empty  = width - filled
    bar    = "█" * filled + "░" * empty

    if pct >= 80:
        color = "RED"
    elif pct >= 60:
        color = "YELLOW"
    else:
        color = "GREEN"

    return _c(f"[{bar}]", color) + f" {pct:5.1f}%"


def _section_header(title: str) -> str:
    width = min(_term_width(), 80)
    line  = "─" * width
    return (
        f"\n{_c(line, 'CYAN')}\n"
        f"  {_c('◆', 'CYAN', bold=True)}  {_c(title.upper(), 'WHITE', bold=True)}\n"
        f"{_c(line, 'CYAN')}"
    )


def _kv_row(label: str, value: str, unit: str = "", label_width: int = 22) -> str:
    label_str = _c(f"  {label:<{label_width}}", "LIGHTBLACK_EX")
    value_str = _c(value, "WHITE", bold=True)
    unit_str  = _c(f" {unit}", "LIGHTBLACK_EX") if unit else ""
    return f"{label_str}{value_str}{unit_str}"


# ─────────────────────────────────────────────
#  CPU display
# ─────────────────────────────────────────────

def render_cpu(cpu_data: Dict, cpu_info: Dict, load_avg: tuple) -> None:
    print(_section_header("CPU Usage"))

    # Model / hardware info
    print(_kv_row("Model",  cpu_info.get("model", "N/A")))
    print(_kv_row("Cores",  cpu_info.get("cores", "?"), "logical cores"))
    print(_kv_row("Speed",  cpu_info.get("mhz",   "?"), "MHz"))
    print(_kv_row("Load Avg",
        f"{load_avg[0]:.2f}  {load_avg[1]:.2f}  {load_avg[2]:.2f}",
        "(1m / 5m / 15m)"))
    print()

    # Overall usage bar
    total = cpu_data.get("total", 0.0)
    label = _c("  Total CPU   ", "CYAN")
    print(f"{label} {_bar(total)}")

    # Per-core bars (up to 8 displayed)
    print()
    shown = 0
    for key, pct in sorted(cpu_data.items()):
        if not key.startswith("core_"):
            continue
        core_num = key.split("_")[1]
        label = _c(f"  Core {core_num:<6}", "CYAN")
        print(f"{label} {_bar(pct, width=16)}")
        shown += 1
        if shown >= 8:
            remaining = sum(1 for k in cpu_data if k.startswith("core_")) - shown
            if remaining > 0:
                print(_c(f"  … and {remaining} more cores", "LIGHTBLACK_EX"))
            break


# ─────────────────────────────────────────────
#  Memory display
# ─────────────────────────────────────────────

def render_memory(mem_data: Dict, swap_data: Dict) -> None:
    print(_section_header("Memory Usage"))

    used_mb  = mem_data.get("used_mb",      0.0)
    total_mb = mem_data.get("total_mb",     0.0)
    free_mb  = mem_data.get("free_mb",      0.0)
    avail_mb = mem_data.get("available_mb", 0.0)
    cache_mb = mem_data.get("cached_mb",    0.0)
    buf_mb   = mem_data.get("buffers_mb",   0.0)
    mem_pct  = mem_data.get("usage_pct",    0.0)

    print(_kv_row("Total",     f"{total_mb:.1f}", "MB"))
    print(_kv_row("Used",      f"{used_mb:.1f}",  "MB"))
    print(_kv_row("Free",      f"{free_mb:.1f}",  "MB"))
    print(_kv_row("Available", f"{avail_mb:.1f}", "MB  (reclaimable)"))
    print(_kv_row("Cached",    f"{cache_mb:.1f}", "MB"))
    print(_kv_row("Buffers",   f"{buf_mb:.1f}",   "MB"))
    print()

    label = _c("  RAM Usage   ", "MAGENTA")
    print(f"{label} {_bar(mem_pct)}")

    # Swap
    s_used  = swap_data.get("used_mb",   0.0)
    s_total = swap_data.get("total_mb",  0.0)
    s_pct   = swap_data.get("usage_pct", 0.0)
    if s_total > 0:
        print()
        print(_kv_row("Swap Total", f"{s_total:.1f}", "MB"))
        print(_kv_row("Swap Used",  f"{s_used:.1f}",  "MB"))
        label = _c("  Swap Usage  ", "YELLOW")
        print(f"{label} {_bar(s_pct)}")
    else:
        print(_kv_row("Swap", "Not configured"))


# ─────────────────────────────────────────────
#  Disk display
# ─────────────────────────────────────────────

def render_disk(disk_data: List[Dict], io_data: Optional[Dict] = None) -> None:
    print(_section_header("Disk Usage"))

    if not disk_data:
        print(_c("  No mounted filesystems found.", "YELLOW"))
        return

    # Table header
    col = "{:<22} {:>9} {:>9} {:>9} {}"
    header = col.format("Mount Point", "Total", "Used", "Free", "Usage")
    print(f"  {_c(header, 'CYAN', bold=True)}")
    print(f"  {_c('─' * 70, 'LIGHTBLACK_EX')}")

    for d in disk_data:
        mount = d["mount"][:21]
        row = col.format(
            mount,
            f"{d['total_gb']:.1f} GB",
            f"{d['used_gb']:.1f} GB",
            f"{d['free_gb']:.1f} GB",
            _bar(d["usage_pct"], width=18),
        )
        print(f"  {row}")

    # I/O throughput (optional)
    if io_data:
        print()
        print(f"  {_c('Disk I/O Throughput', 'CYAN', bold=True)}")
        print(f"  {_c('─' * 50, 'LIGHTBLACK_EX')}")
        io_col = "{:<10} {:>12} {:>12} {:>10}"
        io_hdr = io_col.format("Device", "Read (KB/s)", "Write (KB/s)", "Util %")
        print(f"  {_c(io_hdr, 'YELLOW')}")
        for dev, stats in io_data.items():
            print(f"  {io_col.format(dev, stats['read_kbs'], stats['write_kbs'], stats['util_pct'])}")


# ─────────────────────────────────────────────
#  Process display
# ─────────────────────────────────────────────

def render_processes(procs: List[Dict], sort_by: str = "cpu") -> None:
    sort_label = "CPU" if sort_by == "cpu" else "Memory"
    print(_section_header(f"Top Processes  (sorted by {sort_label})"))

    if not procs:
        print(_c("  No processes found.", "YELLOW"))
        return

    # Dynamic state coloring
    STATE_COLORS = {
        "R": "GREEN", "S": "CYAN", "D": "YELLOW",
        "Z": "RED",   "T": "MAGENTA",
    }

    col = "{:>6} {:<20} {:<10} {:>7} {:>9} {:>8} {}"
    header = col.format("PID", "NAME", "USER", "CPU %", "MEM (MB)", "THREADS", "STATE")
    print(f"  {_c(header, 'CYAN', bold=True)}")
    print(f"  {_c('─' * 78, 'LIGHTBLACK_EX')}")

    for p in procs:
        state       = p.get("state", "?")
        state_color = STATE_COLORS.get(state, "WHITE")
        cpu_color   = "RED" if p["cpu_pct"] > 50 else ("YELLOW" if p["cpu_pct"] > 20 else "WHITE")

        row = col.format(
            p["pid"],
            p["name"][:19],
            p["user"][:9],
            _c(f"{p['cpu_pct']:>6.1f}", cpu_color),
            f"{p['mem_mb']:>8.1f}",
            p["threads"],
            _c(state, state_color, bold=True),
        )
        print(f"  {row}")


# ─────────────────────────────────────────────
#  Dashboard banner
# ─────────────────────────────────────────────

def render_banner() -> None:
    width = min(_term_width(), 80)
    line  = "═" * width
    ts    = __import__("datetime").datetime.now().strftime("%Y-%m-%d  %H:%M:%S")

    print(_c(line, "CYAN", bold=True))
    title = "  ◈  SYSMON  —  Linux System Monitor  v1.0.0"
    time_str = f"  {ts}"
    print(_c(title, "CYAN", bold=True))
    print(_c(time_str, "LIGHTBLACK_EX"))
    print(_c(line, "CYAN", bold=True))


def render_alert(message: str) -> None:
    """Render a highlighted alert line in the terminal."""
    print(f"\n  {_c('⚠  ALERT:', 'RED', bold=True)}  {_c(message, 'YELLOW')}")


def render_footer(log_path: Optional[str] = None) -> None:
    width = min(_term_width(), 80)
    print(_c("\n" + "─" * width, "CYAN"))
    if log_path:
        print(_c(f"  Log → {log_path}", "LIGHTBLACK_EX"))
    print(_c("  sysmon | /proc-based Linux monitor | press Ctrl+C to exit", "LIGHTBLACK_EX"))
    print(_c("─" * width, "CYAN"))
