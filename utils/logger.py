"""
utils/logger.py
===============
Structured, rotating log system for system-monitor.

Features:
  - ISO-8601 timestamps
  - RotatingFileHandler — max 5 MB per file, 5 backups
  - Console handler for WARNING+ (so the dashboard/API stay clean)
  - SysmonLogger class — log snapshots, threshold alerts, metric spikes
  - Alert thresholds configurable at runtime
"""

import os
import logging
import logging.handlers
import time
from typing import Dict, List, Optional


# ─────────────────────────────────────────────
#  Defaults
# ─────────────────────────────────────────────

DEFAULT_LOG_DIR  = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "logs"
)
DEFAULT_LOG_FILE = "system.log"
MAX_BYTES        = 5 * 1024 * 1024   # 5 MB
BACKUP_COUNT     = 5

DEFAULT_THRESHOLDS = {
    "cpu":    80.0,
    "memory": 85.0,
    "disk":   90.0,
}


# ─────────────────────────────────────────────
#  Logger factory
# ─────────────────────────────────────────────

def _build_logger(
    name: str,
    log_dir: str,
    log_file: str,
    level: int = logging.DEBUG,
) -> logging.Logger:
    """
    Create (or fetch) a named logger with:
      - Rotating file handler  (all levels ≥ level)
      - Console stream handler (WARNING+ only)
    """
    logger = logging.getLogger(name)
    if logger.handlers:           # already initialised — return as-is
        return logger

    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, log_file)

    logger.setLevel(level)

    # ── File handler ─────────────────────────────────────────────────────
    file_fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    fh = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    fh.setLevel(level)
    fh.setFormatter(file_fmt)

    # ── Console handler (suppress below WARNING so TUI/API output is clean) ──
    ch = logging.StreamHandler()
    ch.setLevel(logging.WARNING)
    ch.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s — %(message)s",
                                      datefmt="%H:%M:%S"))

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger


# ─────────────────────────────────────────────
#  SysmonLogger — high-level interface
# ─────────────────────────────────────────────

class SysmonLogger:
    """
    High-level logging wrapper for system-monitor.

    Usage:
        log = SysmonLogger()
        log.snapshot(cpu_pct=38.2, mem_pct=64.1, disk_pct=45.0)
        log.check_thresholds(cpu_pct=90.0)   # auto-logs WARNING if exceeded
    """

    def __init__(
        self,
        log_dir:    str = DEFAULT_LOG_DIR,
        log_file:   str = DEFAULT_LOG_FILE,
        thresholds: Optional[Dict[str, float]] = None,
    ) -> None:
        self.log_path   = os.path.join(log_dir, log_file)
        self.thresholds = thresholds or dict(DEFAULT_THRESHOLDS)
        self._log       = _build_logger("sysmon", log_dir, log_file)

    # ── Snapshot ──────────────────────────────────────────────────────────

    def snapshot(
        self,
        cpu_pct:  float,
        mem_pct:  float,
        disk_pct: float = 0.0,
        label:    str   = "SNAPSHOT",
    ) -> None:
        """Write a single-line metrics snapshot to the log file."""
        msg = (
            f"{label} | "
            f"CPU: {cpu_pct:5.1f}% | "
            f"MEM: {mem_pct:5.1f}% | "
            f"DISK: {disk_pct:5.1f}%"
        )
        self._log.info(msg)
        # Inline threshold check after every snapshot
        self.check_thresholds(cpu_pct=cpu_pct, mem_pct=mem_pct,
                              disk_pct=disk_pct)

    # ── Threshold alerts ──────────────────────────────────────────────────

    def check_thresholds(
        self,
        cpu_pct:  Optional[float] = None,
        mem_pct:  Optional[float] = None,
        disk_pct: Optional[float] = None,
    ) -> List[str]:
        """
        Compare values against thresholds; log WARNING and return alert strings.
        """
        alerts: List[str] = []
        checks = [
            ("CPU",  cpu_pct,  self.thresholds.get("cpu",    80.0)),
            ("MEM",  mem_pct,  self.thresholds.get("memory", 85.0)),
            ("DISK", disk_pct, self.thresholds.get("disk",   90.0)),
        ]
        for name, value, threshold in checks:
            if value is not None and value >= threshold:
                msg = f"ALERT | {name} {value:.1f}% ≥ threshold {threshold:.1f}%"
                self._log.warning(msg)
                alerts.append(msg)
        return alerts

    # ── Process spike ─────────────────────────────────────────────────────

    def process_spike(self, proc: Dict) -> None:
        """Log when a single process consumes unexpected resources."""
        self._log.warning(
            f"PROC_SPIKE | PID:{proc['pid']} name:{proc['name']} "
            f"CPU:{proc['cpu_pct']:.1f}% MEM:{proc['mem_mb']:.1f}MB"
        )

    # ── Periodic logging loop ─────────────────────────────────────────────

    def start_periodic(self, interval: int = 60) -> None:
        """
        Block and log a snapshot every *interval* seconds.
        Intended for use as a cron-launched background process.
        """
        from core.cpu    import get_cpu_usage
        from core.memory import get_memory_usage
        from core.disk   import get_disk_space

        self._log.info(
            f"Periodic logging started — interval={interval}s — {self.log_path}"
        )
        try:
            while True:
                cpu  = get_cpu_usage(sample_interval=0.5)
                mem  = get_memory_usage()
                disk = get_disk_space()
                disk_pct = max((d["usage_pct"] for d in disk), default=0.0)
                self.snapshot(
                    cpu_pct  = cpu.get("total",     0.0),
                    mem_pct  = mem.get("usage_pct", 0.0),
                    disk_pct = disk_pct,
                )
                time.sleep(interval)
        except KeyboardInterrupt:
            self._log.info("Periodic logging stopped.")

    # ── Log tail utility ──────────────────────────────────────────────────

    def tail(self, lines: int = 20) -> List[str]:
        """Return the last *lines* entries from the log file."""
        try:
            with open(self.log_path, "r", encoding="utf-8") as fh:
                all_lines = fh.readlines()
            return [l.rstrip() for l in all_lines[-lines:]]
        except FileNotFoundError:
            return ["[no log file found — no snapshots recorded yet]"]

    def path(self) -> str:
        return self.log_path
