#!/usr/bin/env python3
"""
main.py — sysmon CLI Entry Point
=================================
Usage examples:
    python main.py --all
    python main.py --cpu
    python main.py --memory
    python main.py --disk
    python main.py --process --top 5 --sort mem
    python main.py --all --watch 3
    python main.py --log --interval 60
    python main.py --log --tail 20
"""

import sys
import time
import argparse

# Ensure the project root is on the path (for direct execution)
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sysmon.cpu     import get_cpu_usage, get_cpu_info, get_load_average
from sysmon.memory  import get_memory_usage, get_swap_usage
from sysmon.disk    import get_disk_space, get_disk_io
from sysmon.process import get_top_processes, get_process_count
from sysmon.logger  import SysmonLogger
from sysmon.display import (
    render_banner, render_cpu, render_memory, render_disk,
    render_processes, render_footer, render_alert,
)


# ─────────────────────────────────────────────
#  Argument parser
# ─────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sysmon",
        description=(
            "sysmon — A /proc-based Linux System Monitor\n"
            "  Monitor CPU, memory, disk, and processes from the terminal."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  python main.py --all
  python main.py --cpu --memory
  python main.py --process --top 10 --sort mem
  python main.py --all --watch 2
  python main.py --log --interval 30
  python main.py --log --tail 20
""",
    )

    # ── Metric selectors ──────────────────────────────────────────────────
    display = parser.add_argument_group("Metrics")
    display.add_argument(
        "--all", "-a",
        action="store_true",
        help="Show all metrics (CPU + memory + disk + processes)",
    )
    display.add_argument(
        "--cpu", "-c",
        action="store_true",
        help="Show CPU usage and per-core breakdown",
    )
    display.add_argument(
        "--memory", "--mem", "-m",
        action="store_true",
        help="Show RAM and swap usage",
    )
    display.add_argument(
        "--disk", "-d",
        action="store_true",
        help="Show disk space and I/O throughput",
    )
    display.add_argument(
        "--process", "--proc", "-p",
        action="store_true",
        help="Show top processes",
    )

    # ── Process options ───────────────────────────────────────────────────
    proc = parser.add_argument_group("Process Options")
    proc.add_argument(
        "--top", "-n",
        type=int,
        default=10,
        metavar="N",
        help="Number of processes to display (default: 10)",
    )
    proc.add_argument(
        "--sort", "-s",
        choices=["cpu", "mem"],
        default="cpu",
        metavar="FIELD",
        help="Sort processes by 'cpu' or 'mem' (default: cpu)",
    )
    proc.add_argument(
        "--filter", "-f",
        default=None,
        metavar="NAME",
        help="Filter processes by name substring",
    )

    # ── Watch / live refresh ──────────────────────────────────────────────
    live = parser.add_argument_group("Live Mode")
    live.add_argument(
        "--watch", "-w",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Refresh the dashboard every N seconds (like 'watch')",
    )

    # ── Logging ───────────────────────────────────────────────────────────
    log_grp = parser.add_argument_group("Logging")
    log_grp.add_argument(
        "--log", "-l",
        action="store_true",
        help="Enable metric logging mode",
    )
    log_grp.add_argument(
        "--interval", "-i",
        type=int,
        default=60,
        metavar="SEC",
        help="Logging interval in seconds (default: 60, use with --log)",
    )
    log_grp.add_argument(
        "--tail", "-t",
        type=int,
        default=None,
        metavar="N",
        help="Print last N lines from the log file and exit",
    )
    log_grp.add_argument(
        "--log-dir",
        default=os.path.expanduser("~/.sysmon/logs"),
        metavar="DIR",
        help="Directory to store log files (default: ~/.sysmon/logs)",
    )

    # ── Alert thresholds ──────────────────────────────────────────────────
    alerts = parser.add_argument_group("Alert Thresholds")
    alerts.add_argument("--cpu-threshold",  type=float, default=80.0, metavar="PCT")
    alerts.add_argument("--mem-threshold",  type=float, default=85.0, metavar="PCT")
    alerts.add_argument("--disk-threshold", type=float, default=90.0, metavar="PCT")

    return parser


# ─────────────────────────────────────────────
#  Data collection helpers
# ─────────────────────────────────────────────

def collect_all(args: argparse.Namespace) -> dict:
    """Gather all metrics in one pass and return a consolidated dict."""
    data: dict = {}

    if args.cpu or args.all:
        data["cpu"]      = get_cpu_usage(interval=0.5)
        data["cpu_info"] = get_cpu_info()
        data["load_avg"] = get_load_average()

    if args.memory or args.all:
        data["memory"] = get_memory_usage()
        data["swap"]   = get_swap_usage()

    if args.disk or args.all:
        data["disk"]    = get_disk_space()
        data["disk_io"] = get_disk_io(interval=0.3)

    if args.process or args.all:
        data["procs"] = get_top_processes(
            sort_by=args.sort,
            limit=args.top,
            filter_name=args.filter,
        )
        data["proc_count"] = get_process_count()

    return data


# ─────────────────────────────────────────────
#  Rendering pass
# ─────────────────────────────────────────────

def render_all(data: dict, args: argparse.Namespace, logger: SysmonLogger) -> None:
    """Render collected data to the terminal and check thresholds."""
    render_banner()

    # CPU
    if "cpu" in data:
        render_cpu(data["cpu"], data["cpu_info"], data["load_avg"])

    # Memory
    if "memory" in data:
        render_memory(data["memory"], data.get("swap", {}))

    # Disk
    if "disk" in data:
        render_disk(data["disk"], data.get("disk_io"))

    # Processes
    if "procs" in data:
        pc = data.get("proc_count", {})
        render_processes(data["procs"], sort_by=args.sort)
        if pc:
            total = pc.get("total", 0)
            run   = pc.get("R", 0)
            sleep = pc.get("S", 0)
            zombie= pc.get("Z", 0)
            print(
                f"\n  {_dim('Total:')} {total}  "
                f"{_dim('Running:')} {run}  "
                f"{_dim('Sleeping:')} {sleep}  "
                f"{_dim('Zombie:')} {zombie}"
            )

    # Threshold alerts
    cpu_pct  = data.get("cpu",    {}).get("total",     0.0)
    mem_pct  = data.get("memory", {}).get("usage_pct", 0.0)
    disk_pct = max((d.get("usage_pct", 0.0) for d in data.get("disk", [])), default=0.0)

    alerts = logger.check_thresholds(
        cpu_pct=cpu_pct, mem_pct=mem_pct, disk_pct=disk_pct
    )
    for alert in alerts:
        render_alert(alert)

    render_footer(log_path=logger.get_log_path())


def _dim(text: str) -> str:
    """Quick dim helper (avoid importing display internals)."""
    return f"\033[90m{text}\033[0m"


# ─────────────────────────────────────────────
#  Logging modes
# ─────────────────────────────────────────────

def run_log_tail(logger: SysmonLogger, lines: int) -> None:
    """Print last N lines from the log and exit."""
    entries = logger.tail_log(lines)
    print(f"\033[96m{'─'*70}\033[0m")
    print(f"\033[1;97m  Last {lines} log entries — {logger.get_log_path()}\033[0m")
    print(f"\033[96m{'─'*70}\033[0m")
    for entry in entries:
        print(f"  {entry}")
    print(f"\033[96m{'─'*70}\033[0m")


# ─────────────────────────────────────────────
#  Main
# ─────────────────────────────────────────────

def main() -> None:
    parser = build_parser()
    args   = parser.parse_args()

    # Default: show all if no metric flag given
    if not any([args.cpu, args.memory, args.disk, args.process, args.all,
                args.log]):
        args.all = True

    # Build logger
    logger = SysmonLogger(
        log_dir=args.log_dir,
        thresholds={
            "cpu":    args.cpu_threshold,
            "memory": args.mem_threshold,
            "disk":   args.disk_threshold,
        },
    )

    # ── Log tail mode ─────────────────────────────────────────────────────
    if args.tail is not None:
        run_log_tail(logger, args.tail)
        return

    # ── Periodic background logging mode ──────────────────────────────────
    if args.log and not args.watch:
        print(f"\033[96mStarting periodic logging every {args.interval}s\033[0m")
        print(f"\033[90mLog file: {logger.get_log_path()}\033[0m")
        print("\033[90mPress Ctrl+C to stop.\033[0m\n")
        logger.start_periodic_logging(interval=args.interval)
        return

    # ── Single-shot display mode ───────────────────────────────────────────
    if args.watch is None:
        data = collect_all(args)
        render_all(data, args, logger)
        # Also log the snapshot
        if "cpu" in data and "memory" in data:
            logger.log_snapshot(data["cpu"], data["memory"], data.get("disk", []))
        return

    # ── Watch (live refresh) mode ─────────────────────────────────────────
    try:
        while True:
            # Clear screen portably
            os.system("clear" if os.name != "nt" else "cls")
            data = collect_all(args)
            render_all(data, args, logger)
            if "cpu" in data and "memory" in data:
                logger.log_snapshot(data["cpu"], data["memory"], data.get("disk", []))
            print(f"\n  \033[90mRefreshing every {args.watch}s — Ctrl+C to quit\033[0m")
            time.sleep(args.watch)
    except KeyboardInterrupt:
        print("\n\033[96m  Monitoring stopped.\033[0m\n")


if __name__ == "__main__":
    main()
