"""
logger.py — System Metrics Logger
Provides structured, timestamped logging of system metrics to a log file.
Supports periodic snapshots, threshold-based warnings, and log rotation.
"""

import os
import time
import logging
import logging.handlers
from datetime import datetime
from typing import Dict, Optional


# ─────────────────────────────────────────────
#  Default configuration
# ─────────────────────────────────────────────

DEFAULT_LOG_DIR  = os.path.expanduser("~/.sysmon/logs")
DEFAULT_LOG_FILE = "sysmon.log"
MAX_LOG_BYTES    = 5 * 1024 * 1024   # 5 MB per file
BACKUP_COUNT     = 5                  # keep 5 rotated files

# Alert thresholds (%) — can be overridden at runtime
DEFAULT_THRESHOLDS = {
    "cpu":    80.0,
    "memory": 85.0,
    "disk":   90.0,
    "swap":   70.0,
}


# ─────────────────────────────────────────────
#  Logger setup
# ─────────────────────────────────────────────

def _ensure_log_dir(log_dir: str) -> None:
    os.makedirs(log_dir, exist_ok=True)


def get_logger(
    name: str = "sysmon",
    log_dir: str = DEFAULT_LOG_DIR,
    log_file: str = DEFAULT_LOG_FILE,
    level: int = logging.INFO,
) -> logging.Logger:
    """
    Build (or retrieve) a named logger with:
      - Rotating file handler (5 MB × 5 backups)
      - Console handler (WARNING+ only)
      - ISO-8601 timestamps in log entries
    """
    logger = logging.getLogger(name)

    # Return existing logger if already configured (avoid duplicate handlers)
    if logger.handlers:
        return logger

    _ensure_log_dir(log_dir)
    log_path = os.path.join(log_dir, log_file)

    logger.setLevel(level)

    # ── File handler (rotating) ──────────────────────────────────────────
    file_fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    file_handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=MAX_LOG_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(file_fmt)

    # ── Console handler (warnings and above only) ────────────────────────
    console_fmt = logging.Formatter(
        fmt="[%(asctime)s] %(levelname)s — %(message)s",
        datefmt="%H:%M:%S",
    )
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(console_fmt)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    return logger


# ─────────────────────────────────────────────
#  SysmonLogger — high-level logging interface
# ─────────────────────────────────────────────

class SysmonLogger:
    """
    High-level wrapper around Python logging for sysmon metrics.

    Usage:
        log = SysmonLogger()
        log.log_snapshot(cpu_data, mem_data, disk_data)
        log.check_thresholds(cpu_pct=85.0)
    """

    def __init__(
        self,
        log_dir: str = DEFAULT_LOG_DIR,
        log_file: str = DEFAULT_LOG_FILE,
        thresholds: Optional[Dict[str, float]] = None,
    ):
        self.log_path   = os.path.join(log_dir, log_file)
        self.thresholds = thresholds or dict(DEFAULT_THRESHOLDS)
        self._logger    = get_logger(log_dir=log_dir, log_file=log_file)

    # ── Snapshot logging ─────────────────────────────────────────────────

    def log_snapshot(
        self,
        cpu_data: Dict,
        mem_data: Dict,
        disk_data: list,
        label: str = "SNAPSHOT",
    ) -> None:
        """
        Write a single timestamped metrics snapshot to the log file.
        """
        cpu_pct  = cpu_data.get("total", 0.0)
        mem_pct  = mem_data.get("usage_pct", 0.0)
        mem_used = mem_data.get("used_mb", 0.0)
        mem_tot  = mem_data.get("total_mb", 0.0)

        # Disk: log worst-case (highest usage) mount
        disk_pct = max((d.get("usage_pct", 0.0) for d in disk_data), default=0.0)

        msg = (
            f"{label} | "
            f"CPU: {cpu_pct:5.1f}% | "
            f"MEM: {mem_pct:5.1f}% ({mem_used:.0f}/{mem_tot:.0f} MB) | "
            f"DISK(max): {disk_pct:5.1f}%"
        )
        self._logger.info(msg)

        # Inline threshold checks → emit WARNINGs automatically
        self.check_thresholds(
            cpu_pct=cpu_pct,
            mem_pct=mem_pct,
            disk_pct=disk_pct,
        )

    def log_process_spike(self, proc: Dict) -> None:
        """Log when a single process consumes unusual resources."""
        self._logger.warning(
            f"PROC_SPIKE | PID:{proc['pid']} name:{proc['name']} "
            f"CPU:{proc['cpu_pct']:.1f}% MEM:{proc['mem_mb']:.1f}MB"
        )

    # ── Threshold checking ───────────────────────────────────────────────

    def check_thresholds(
        self,
        cpu_pct:  Optional[float] = None,
        mem_pct:  Optional[float] = None,
        disk_pct: Optional[float] = None,
        swap_pct: Optional[float] = None,
    ) -> List[str]:
        """
        Compare metric values against configured thresholds.
        Logs WARNING entries and returns list of triggered alert strings.
        """
        alerts: List[str] = []

        checks = [
            ("CPU",   cpu_pct,  self.thresholds.get("cpu",    80.0)),
            ("MEM",   mem_pct,  self.thresholds.get("memory", 85.0)),
            ("DISK",  disk_pct, self.thresholds.get("disk",   90.0)),
            ("SWAP",  swap_pct, self.thresholds.get("swap",   70.0)),
        ]
        for name, value, threshold in checks:
            if value is not None and value >= threshold:
                msg = f"ALERT | {name} usage {value:.1f}% exceeds threshold {threshold:.1f}%"
                self._logger.warning(msg)
                alerts.append(msg)

        return alerts

    # ── Periodic logging loop ────────────────────────────────────────────

    def start_periodic_logging(self, interval: int = 60) -> None:
        """
        Block and log metrics every *interval* seconds.
        Designed to be run as a background process or via cron entry.

        Import here to avoid circular deps — modules import logger freely.
        """
        from sysmon.cpu    import get_cpu_usage
        from sysmon.memory import get_memory_usage, get_swap_usage
        from sysmon.disk   import get_disk_space

        self._logger.info(
            f"Periodic logging started (interval={interval}s) "
            f"| log → {self.log_path}"
        )

        try:
            while True:
                cpu_data  = get_cpu_usage(interval=0.5)
                mem_data  = get_memory_usage()
                disk_data = get_disk_space()
                self.log_snapshot(cpu_data, mem_data, disk_data)
                time.sleep(interval)
        except KeyboardInterrupt:
            self._logger.info("Periodic logging stopped by user.")

    # ── Utility ──────────────────────────────────────────────────────────

    def get_log_path(self) -> str:
        return self.log_path

    def tail_log(self, lines: int = 20) -> List[str]:
        """Return the last *lines* entries from the log file."""
        try:
            with open(self.log_path, "r", encoding="utf-8") as fh:
                all_lines = fh.readlines()
            return [l.rstrip() for l in all_lines[-lines:]]
        except FileNotFoundError:
            return ["[log file not found — no snapshots recorded yet]"]


# Fix missing import at top of check_thresholds return type
from typing import List  # noqa: E402 — intentional placement
