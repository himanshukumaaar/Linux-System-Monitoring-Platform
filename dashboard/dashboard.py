"""
dashboard/dashboard.py
=======================
Interactive real-time TUI dashboard using Python's built-in curses library.

Layout (terminal rows):
    Row 0-1   : Banner (hostname, time, uptime)
    Row 2-8   : CPU section (overall bar + per-core)
    Row 9-15  : Memory section (RAM + Swap)
    Row 16-19 : Disk section
    Row 20+   : Process table

Keyboard controls:
    c  → sort processes by CPU   (default)
    m  → sort processes by memory
    n  → sort processes by name
    p  → sort processes by PID
    q  → quit

Refresh: every 1 second (configurable via REFRESH_INTERVAL)
"""

import curses
import time
import os
import sys
import socket
from typing import Dict, List

# ── Ensure project root on sys.path ──────────────────────────────────────────
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.cpu     import get_cpu_usage, get_load_average
from core.memory  import get_memory_usage, get_swap_usage
from core.disk    import get_disk_space
from core.process import get_top_processes, get_process_counts

REFRESH_INTERVAL = 1   # seconds between screen refreshes
MAX_PROCS        = 15  # max process rows in table


# ─────────────────────────────────────────────
#  Colour pair indices
# ─────────────────────────────────────────────

C_NORMAL  = 0
C_HEADER  = 1   # bold cyan header
C_GREEN   = 2   # low usage
C_YELLOW  = 3   # medium usage
C_RED     = 4   # high usage / alerts
C_CYAN    = 5   # section titles
C_DIM     = 6   # secondary text
C_WHITE   = 7   # values
C_REVERSE = 8   # selected row / table header


def _init_colors() -> None:
    """Initialise colour pairs. Called once after curses.start_color()."""
    curses.start_color()
    curses.use_default_colors()   # allow -1 for transparent background

    curses.init_pair(C_HEADER,  curses.COLOR_CYAN,    -1)
    curses.init_pair(C_GREEN,   curses.COLOR_GREEN,   -1)
    curses.init_pair(C_YELLOW,  curses.COLOR_YELLOW,  -1)
    curses.init_pair(C_RED,     curses.COLOR_RED,     -1)
    curses.init_pair(C_CYAN,    curses.COLOR_CYAN,    -1)
    curses.init_pair(C_DIM,     8,                    -1)  # dark grey
    curses.init_pair(C_WHITE,   curses.COLOR_WHITE,   -1)
    curses.init_pair(C_REVERSE, curses.COLOR_BLACK,   curses.COLOR_CYAN)


# ─────────────────────────────────────────────
#  Safe addstr helper
# ─────────────────────────────────────────────

def _put(win, row: int, col: int, text: str, attr: int = 0) -> None:
    """Write text at (row, col) clipped to the window width. Never raises."""
    max_y, max_x = win.getmaxyx()
    if row >= max_y or col >= max_x:
        return
    available = max_x - col
    if available <= 0:
        return
    try:
        win.addstr(row, col, text[:available], attr)
    except curses.error:
        pass   # writing to bottom-right corner raises; ignore


# ─────────────────────────────────────────────
#  ASCII progress bar (returns a plain string)
# ─────────────────────────────────────────────

def _bar_str(pct: float, width: int = 20) -> str:
    filled = int(min(pct, 100) / 100 * width)
    return "█" * filled + "░" * (width - filled)


def _bar_attr(pct: float) -> int:
    """Return the curses colour attribute for a given percentage."""
    if pct >= 80:
        return curses.color_pair(C_RED)   | curses.A_BOLD
    if pct >= 60:
        return curses.color_pair(C_YELLOW)
    return curses.color_pair(C_GREEN)


# ─────────────────────────────────────────────
#  Section drawing helpers
# ─────────────────────────────────────────────

def _draw_section_header(win, row: int, title: str) -> None:
    _, max_x = win.getmaxyx()
    _put(win, row, 0, "─" * max_x,
         curses.color_pair(C_CYAN))
    _put(win, row + 1, 2, f"◆  {title.upper()}",
         curses.color_pair(C_HEADER) | curses.A_BOLD)


def _draw_bar(win, row: int, col: int, label: str,
              pct: float, bar_w: int = 20) -> None:
    """Render a labelled progress bar on a single row."""
    _put(win, row, col, f"{label:<14}", curses.color_pair(C_CYAN))
    bar = _bar_str(pct, bar_w)
    _put(win, row, col + 14, f"[{bar}]", _bar_attr(pct))
    _put(win, row, col + 14 + bar_w + 2, f"{pct:5.1f}%",
         curses.color_pair(C_WHITE) | curses.A_BOLD)


# ─────────────────────────────────────────────
#  Banner
# ─────────────────────────────────────────────

def _draw_banner(win, row: int, sort_by: str) -> int:
    """Draw the top banner; returns next available row."""
    _, max_x = win.getmaxyx()
    _put(win, row, 0, "═" * max_x,
         curses.color_pair(C_HEADER) | curses.A_BOLD)
    row += 1

    host     = socket.gethostname()
    ts       = time.strftime("%Y-%m-%d  %H:%M:%S")
    title    = f"  ◈  system-monitor   host: {host}   {ts}"
    controls = f"  [c]CPU  [m]MEM  [n]NAME  [p]PID  [q]quit   sort: {sort_by.upper()}"

    _put(win, row, 0, title,
         curses.color_pair(C_HEADER) | curses.A_BOLD)
    _put(win, row, max_x - len(controls) - 1, controls,
         curses.color_pair(C_DIM))
    row += 1

    _put(win, row, 0, "═" * max_x,
         curses.color_pair(C_HEADER) | curses.A_BOLD)
    row += 1
    return row


# ─────────────────────────────────────────────
#  CPU section
# ─────────────────────────────────────────────

def _draw_cpu(win, row: int, cpu_data: Dict, load: tuple) -> int:
    _draw_section_header(win, row, "CPU")
    row += 2

    total = cpu_data.get("total", 0.0)
    l1, l5, l15 = load
    _put(win, row, 2,
         f"Load: {l1:.2f}  {l5:.2f}  {l15:.2f}  (1m/5m/15m)",
         curses.color_pair(C_DIM))
    row += 1

    _draw_bar(win, row, 2, "Total CPU", total, 28)
    row += 1

    # Per-core (up to 8, two columns)
    cores = sorted([(k, v) for k, v in cpu_data.items() if k.startswith("core_")])
    col_w = 40
    for i, (key, pct) in enumerate(cores[:8]):
        num    = key.split("_")[1]
        draw_r = row + (i // 2)
        draw_c = 2 + (i % 2) * col_w
        _draw_bar(win, draw_r, draw_c, f"Core {num}", pct, 18)

    row += max(1, (min(len(cores), 8) + 1) // 2)
    row += 1
    return row


# ─────────────────────────────────────────────
#  Memory section
# ─────────────────────────────────────────────

def _draw_memory(win, row: int, mem: Dict, swap: Dict) -> int:
    _draw_section_header(win, row, "Memory")
    row += 2

    used_mb  = mem.get("used_mb",     0.0)
    total_mb = mem.get("total_mb",    0.0)
    mem_pct  = mem.get("usage_pct",   0.0)

    _draw_bar(win, row, 2, "RAM", mem_pct, 28)
    _put(win, row, 52,
         f"{used_mb:.0f} / {total_mb:.0f} MB",
         curses.color_pair(C_DIM))
    row += 1

    if swap.get("total_mb", 0) > 0:
        _draw_bar(win, row, 2, "Swap", swap.get("usage_pct", 0.0), 28)
        _put(win, row, 52,
             f"{swap['used_mb']:.0f} / {swap['total_mb']:.0f} MB",
             curses.color_pair(C_DIM))
        row += 1

    # Extra stats
    _put(win, row, 2,
         f"Available: {mem.get('available_mb',0):.0f} MB   "
         f"Cached: {mem.get('cached_mb',0):.0f} MB   "
         f"Buffers: {mem.get('buffers_mb',0):.0f} MB",
         curses.color_pair(C_DIM))
    row += 2
    return row


# ─────────────────────────────────────────────
#  Disk section
# ─────────────────────────────────────────────

def _draw_disk(win, row: int, disks: List[Dict]) -> int:
    _draw_section_header(win, row, "Disk")
    row += 2

    if not disks:
        _put(win, row, 2, "No real filesystems found.", curses.color_pair(C_YELLOW))
        return row + 2

    for d in disks[:4]:    # show at most 4 mount points
        mount = d["mount"][:16]
        _draw_bar(win, row, 2, mount, d["usage_pct"], 22)
        _put(win, row, 50,
             f"{d['used_gb']:.1f}/{d['total_gb']:.1f} GB",
             curses.color_pair(C_DIM))
        row += 1

    row += 1
    return row


# ─────────────────────────────────────────────
#  Process table
# ─────────────────────────────────────────────

def _draw_processes(win, row: int, procs: List[Dict],
                    sort_by: str, counts: Dict) -> int:
    _draw_section_header(win, row, "Processes")
    row += 2

    total_p = counts.get("total", 0)
    r_p     = counts.get("R", 0)
    z_p     = counts.get("Z", 0)
    _put(win, row, 2,
         f"Total: {total_p}  Running: {r_p}  Zombie: {z_p}",
         curses.color_pair(C_DIM))
    row += 1

    # Table header
    hfmt = f"{'PID':>6}  {'NAME':<18} {'USER':<10} {'CPU%':>6} {'MEM MB':>8} {'THR':>5}  STATE"
    _put(win, row, 2, hfmt, curses.color_pair(C_REVERSE) | curses.A_BOLD)
    row += 1

    STATE_ATTR = {
        "R": curses.color_pair(C_GREEN)  | curses.A_BOLD,
        "S": curses.color_pair(C_CYAN),
        "D": curses.color_pair(C_YELLOW) | curses.A_BOLD,
        "Z": curses.color_pair(C_RED)    | curses.A_BOLD,
        "T": curses.color_pair(C_YELLOW),
    }

    max_y, max_x = win.getmaxyx()
    for p in procs:
        if row >= max_y - 1:
            break
        cpu_attr = (curses.color_pair(C_RED)    | curses.A_BOLD if p["cpu_pct"] > 50 else
                    curses.color_pair(C_YELLOW)                  if p["cpu_pct"] > 20 else
                    curses.color_pair(C_WHITE))

        line = (
            f"  {p['pid']:>6}  "
            f"{p['name'][:17]:<18} "
            f"{p['user'][:9]:<10} "
        )
        _put(win, row, 0, line, curses.color_pair(C_NORMAL))

        cpu_str = f"{p['cpu_pct']:>6.1f}"
        _put(win, row, len(line), cpu_str, cpu_attr)

        rest = f" {p['mem_mb']:>8.1f} {p['threads']:>5}  "
        _put(win, row, len(line) + len(cpu_str), rest,
             curses.color_pair(C_NORMAL))

        state_attr = STATE_ATTR.get(p["state"], curses.color_pair(C_NORMAL))
        _put(win, row, len(line) + len(cpu_str) + len(rest),
             p["state"], state_attr)

        row += 1

    return row


# ─────────────────────────────────────────────
#  Main dashboard loop
# ─────────────────────────────────────────────

def _dashboard_main(stdscr: "curses.window") -> None:
    _init_colors()
    curses.curs_set(0)                 # hide cursor
    stdscr.nodelay(True)               # non-blocking getch()
    stdscr.timeout(REFRESH_INTERVAL * 1000)

    sort_by = "cpu"

    while True:
        # ── Input handling ────────────────────────────────────────────────
        key = stdscr.getch()
        if key == ord("q"):
            break
        elif key == ord("c"):
            sort_by = "cpu"
        elif key == ord("m"):
            sort_by = "mem"
        elif key == ord("n"):
            sort_by = "name"
        elif key == ord("p"):
            sort_by = "pid"

        # ── Collect metrics ───────────────────────────────────────────────
        try:
            cpu_data = get_cpu_usage(sample_interval=0.25)
            load     = get_load_average()
            mem      = get_memory_usage()
            swap     = get_swap_usage()
            disks    = get_disk_space()
            procs    = get_top_processes(sort_by=sort_by, limit=MAX_PROCS)
            counts   = get_process_counts()
        except Exception:
            # Never let a transient /proc read crash the dashboard
            stdscr.clear()
            _put(stdscr, 2, 2, "Error reading metrics — retrying…",
                 curses.color_pair(C_RED))
            stdscr.refresh()
            time.sleep(REFRESH_INTERVAL)
            continue

        # ── Render ────────────────────────────────────────────────────────
        stdscr.erase()

        row = _draw_banner(stdscr, 0, sort_by)
        row = _draw_cpu(stdscr,    row, cpu_data, load)
        row = _draw_memory(stdscr, row, mem, swap)
        row = _draw_disk(stdscr,   row, disks)
        _draw_processes(stdscr,    row, procs, sort_by, counts)

        stdscr.refresh()
        # Sleep is handled by stdscr.timeout above (blocks getch for 1s)


def run() -> None:
    """Entry point — wraps curses.wrapper for clean terminal restore on exit."""
    try:
        curses.wrapper(_dashboard_main)
    except KeyboardInterrupt:
        pass
    print("\nsystem-monitor dashboard exited.\n")


if __name__ == "__main__":
    run()
