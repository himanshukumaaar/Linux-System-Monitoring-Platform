"""
cli/main.py
===========
Argparse-based CLI for system-monitor.
Provides clean tabular output for CPU, memory, disk, and process metrics.

Entry point:
    python -m cli.main [options]
    OR
    python cli/main.py [options]

Examples:
    python cli/main.py --all
    python cli/main.py --cpu --memory
    python cli/main.py --process --top 5 --sort mem
    python cli/main.py --process --filter nginx
    python cli/main.py --all --watch 2
    python cli/main.py --log-tail 20
"""

import sys
import os
import time
import argparse

# ── Ensure project root is on sys.path ────────────────────────────────────────
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.cpu     import get_cpu_usage, get_cpu_info, get_load_average
from core.memory  import get_memory_usage, get_swap_usage
from core.disk    import get_disk_space, get_disk_io
from core.process import get_top_processes, get_process_counts
from utils.logger import SysmonLogger


# ─────────────────────────────────────────────
#  ANSI colour helpers (no mandatory dependency)
# ─────────────────────────────────────────────

_NO_COLOR = not sys.stdout.isatty() or os.environ.get("NO_COLOR")

def _ansi(code: str, text: str) -> str:
    return text if _NO_COLOR else f"\033[{code}m{text}\033[0m"

def cyan(t):   return _ansi("96", t)
def green(t):  return _ansi("92", t)
def yellow(t): return _ansi("93", t)
def red(t):    return _ansi("91", t)
def bold(t):   return _ansi("1",  t)
def dim(t):    return _ansi("90", t)
def white(t):  return _ansi("97", t)


# ─────────────────────────────────────────────
#  Rendering primitives
# ─────────────────────────────────────────────

def _bar(pct: float, width: int = 20) -> str:
    """Colour-coded ASCII progress bar."""
    filled = int(min(pct, 100) / 100 * width)
    b = "█" * filled + "░" * (width - filled)
    colour = red if pct >= 80 else (yellow if pct >= 60 else green)
    return colour(f"[{b}]") + f" {pct:5.1f}%"


def _section(title: str) -> None:
    sep = cyan("─" * 70)
    print(f"\n{sep}")
    print(f"  {cyan('◆')}  {bold(white(title.upper()))}")
    print(sep)


def _kv(label: str, value: str, unit: str = "", lw: int = 22) -> None:
    print(f"  {dim(f'{label:<{lw}}')} {bold(white(value))}"
          + (f"  {dim(unit)}" if unit else ""))


# ─────────────────────────────────────────────
#  Per-section renderers
# ─────────────────────────────────────────────

def display_cpu() -> float:
    info  = get_cpu_info()
    load  = get_load_average()
    usage = get_cpu_usage(sample_interval=0.5)
    total = usage.get("total", 0.0)

    _section("CPU Usage")
    _kv("Model",    info.get("model", "N/A"))
    _kv("Cores",    info.get("cores", "?"),  "logical")
    _kv("Clock",    info.get("mhz",   "?"),  "MHz")
    _kv("Load Avg", f"{load[0]:.2f}  {load[1]:.2f}  {load[2]:.2f}",
                    "(1m / 5m / 15m)")
    print()
    print(f"  {cyan('Total CPU    ')} {_bar(total)}")
    print()

    # Per-core (up to 16 shown)
    cores = [(k, v) for k, v in sorted(usage.items()) if k.startswith("core_")]
    for key, pct in cores[:16]:
        num = key.split("_")[1]
        print(f"  {cyan(f'Core {num:<7}')} {_bar(pct, 16)}")
    if len(cores) > 16:
        print(dim(f"  … {len(cores)-16} more cores omitted"))

    return total


def display_memory() -> float:
    mem  = get_memory_usage()
    swap = get_swap_usage()
    mem_pct = mem.get("usage_pct", 0.0)

    _section("Memory Usage")
    _kv("Total",     f"{mem['total_mb']:.1f}",     "MB")
    _kv("Used",      f"{mem['used_mb']:.1f}",      "MB")
    _kv("Free",      f"{mem['free_mb']:.1f}",      "MB")
    _kv("Available", f"{mem['available_mb']:.1f}",  "MB  (reclaimable)")
    _kv("Cached",    f"{mem['cached_mb']:.1f}",    "MB")
    _kv("Buffers",   f"{mem['buffers_mb']:.1f}",   "MB")
    print()
    print(f"  {cyan('RAM Usage    ')} {_bar(mem_pct)}")

    if swap["total_mb"] > 0:
        print()
        _kv("Swap Total",  f"{swap['total_mb']:.1f}", "MB")
        _kv("Swap Used",   f"{swap['used_mb']:.1f}",  "MB")
        print(f"  {cyan('Swap Usage   ')} {_bar(swap['usage_pct'])}")
    else:
        print(f"\n  {dim('Swap: not configured')}")

    return mem_pct


def display_disk() -> float:
    disks = get_disk_space()

    _section("Disk Usage")
    if not disks:
        print(yellow("  No mounted filesystems found."))
        return 0.0

    # Table header
    hdr = f"{'Mount':<24} {'Total':>8} {'Used':>8} {'Free':>8}  {'Usage'}"
    print(f"  {bold(cyan(hdr))}")
    print(f"  {dim('─' * 68)}")

    for d in disks:
        row = (
            f"  {d['mount'][:23]:<23} "
            f"{d['total_gb']:>7.1f}G "
            f"{d['used_gb']:>7.1f}G "
            f"{d['free_gb']:>7.1f}G  "
            f"{_bar(d['usage_pct'], 18)}"
        )
        print(row)

    return max(d["usage_pct"] for d in disks)


def display_processes(sort_by: str = "cpu", limit: int = 10,
                      filter_name: str = None) -> None:
    procs  = get_top_processes(sort_by=sort_by, limit=limit,
                               filter_name=filter_name)
    counts = get_process_counts()

    _section(f"Top Processes  (sort: {sort_by.upper()})")

    # Summary line
    total_p = counts.get("total", 0)
    run_p   = counts.get("R", 0)
    slp_p   = counts.get("S", 0)
    zom_p   = counts.get("Z", 0)
    print(dim(f"  Processes: {total_p}  Running: {run_p}  "
              f"Sleeping: {slp_p}  Zombie: {zom_p}"))
    print()

    # Table
    hfmt = f"{'PID':>6}  {'NAME':<20} {'USER':<10} {'CPU%':>6} {'MEM MB':>8} {'THR':>5}  STATE"
    print(f"  {bold(cyan(hfmt))}")
    print(f"  {dim('─' * 72)}")

    STATE_COLOR = {"R": green, "S": cyan, "D": yellow, "Z": red, "T": yellow}

    for p in procs:
        cpu_c   = red if p["cpu_pct"] > 50 else (yellow if p["cpu_pct"] > 20 else white)
        sc      = STATE_COLOR.get(p["state"], white)
        cpu_str = f"{p['cpu_pct']:>6.1f}"
        row     = (
            f"  {p['pid']:>6}  "
            f"{p['name'][:19]:<20} "
            f"{p['user'][:9]:<10} "
            f"{cpu_c(cpu_str)} "
            f"{p['mem_mb']:>8.1f} "
            f"{p['threads']:>5}  "
            f"{sc(bold(p['state']))}"
        )
        print(row)


# ─────────────────────────────────────────────
#  Banner + footer
# ─────────────────────────────────────────────

def _banner() -> None:
    import datetime
    ts = datetime.datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
    w  = 70
    print(bold(cyan("═" * w)))
    print(bold(cyan(f"  ◈  system-monitor — Linux System Monitor  v2.0.0")))
    print(dim(f"  {ts}"))
    print(bold(cyan("═" * w)))


def _footer(log_path: str = "") -> None:
    print(dim("\n" + "─" * 70))
    if log_path:
        print(dim(f"  Log → {log_path}"))
    print(dim("  system-monitor | /proc-based | Ctrl+C to exit"))
    print(dim("─" * 70))


# ─────────────────────────────────────────────
#  Argument parser
# ─────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="system-monitor",
        description="system-monitor — /proc-based Linux System Monitor",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  python cli/main.py --all
  python cli/main.py --cpu --memory
  python cli/main.py --process --top 5 --sort mem
  python cli/main.py --all --watch 2
  python cli/main.py --log-tail 20
""",
    )

    # Metric selectors
    m = p.add_argument_group("Metrics")
    m.add_argument("--all",     "-a", action="store_true", help="All metrics")
    m.add_argument("--cpu",     "-c", action="store_true", help="CPU usage")
    m.add_argument("--memory",  "-m", action="store_true", help="RAM + swap")
    m.add_argument("--disk",    "-d", action="store_true", help="Disk usage")
    m.add_argument("--process", "-p", action="store_true", help="Top processes")

    # Process options
    pr = p.add_argument_group("Process Options")
    pr.add_argument("--top",    "-n", type=int, default=10, metavar="N",
                    help="Number of processes (default: 10)")
    pr.add_argument("--sort",   "-s", choices=["cpu","mem","pid","name"],
                    default="cpu", metavar="FIELD",
                    help="Sort: cpu|mem|pid|name (default: cpu)")
    pr.add_argument("--filter", "-f", default=None, metavar="NAME",
                    help="Filter processes by name substring")

    # Watch mode
    p.add_argument("--watch", "-w", type=float, default=None, metavar="SEC",
                   help="Live refresh every N seconds")

    # Logging
    lg = p.add_argument_group("Logging")
    lg.add_argument("--log",      action="store_true",
                    help="Enable periodic file logging (blocks)")
    lg.add_argument("--log-interval", type=int, default=60, metavar="SEC",
                    help="Logging interval seconds (default: 60)")
    lg.add_argument("--log-tail", type=int, default=None, metavar="N",
                    help="Print last N log lines and exit")

    # Thresholds
    th = p.add_argument_group("Alert Thresholds")
    th.add_argument("--cpu-threshold",  type=float, default=80.0, metavar="PCT")
    th.add_argument("--mem-threshold",  type=float, default=85.0, metavar="PCT")
    th.add_argument("--disk-threshold", type=float, default=90.0, metavar="PCT")

    return p


# ─────────────────────────────────────────────
#  Main
# ─────────────────────────────────────────────

def run_once(args: argparse.Namespace, logger: SysmonLogger) -> None:
    """Collect and display all requested metrics once."""
    _banner()

    cpu_pct = disk_pct = mem_pct = 0.0

    if args.cpu or args.all:
        cpu_pct = display_cpu()

    if args.memory or args.all:
        mem_pct = display_memory()

    if args.disk or args.all:
        disk_pct = display_disk()

    if args.process or args.all:
        display_processes(
            sort_by=args.sort, limit=args.top, filter_name=args.filter
        )

    # Log snapshot + check thresholds
    logger.snapshot(cpu_pct=cpu_pct, mem_pct=mem_pct, disk_pct=disk_pct)
    alerts = logger.check_thresholds(cpu_pct, mem_pct, disk_pct)
    for alert in alerts:
        print(f"\n  {red('⚠  ALERT:')}  {yellow(alert)}")

    _footer(logger.path())


def main() -> None:
    parser = build_parser()
    args   = parser.parse_args()

    logger = SysmonLogger(thresholds={
        "cpu":    args.cpu_threshold,
        "memory": args.mem_threshold,
        "disk":   args.disk_threshold,
    })

    # Default: show all if nothing specified
    if not any([args.cpu, args.memory, args.disk, args.process,
                args.all, args.log, args.log_tail]):
        args.all = True

    # Log tail mode
    if args.log_tail is not None:
        entries = logger.tail(args.log_tail)
        print(cyan("─" * 70))
        print(bold(white(f"  Last {args.log_tail} log entries — {logger.path()}")))
        print(cyan("─" * 70))
        for e in entries:
            print(f"  {e}")
        print(cyan("─" * 70))
        return

    # Background periodic logging
    if args.log:
        print(cyan(f"Periodic logging every {args.log_interval}s → {logger.path()}"))
        print(dim("Press Ctrl+C to stop."))
        logger.start_periodic(args.log_interval)
        return

    # Single-shot
    if args.watch is None:
        run_once(args, logger)
        return

    # Watch (live refresh) mode
    try:
        while True:
            os.system("clear")
            run_once(args, logger)
            print(dim(f"\n  Refreshing every {args.watch}s — Ctrl+C to quit"))
            time.sleep(args.watch)
    except KeyboardInterrupt:
        print(cyan("\n  Monitoring stopped.\n"))


if __name__ == "__main__":
    main()
