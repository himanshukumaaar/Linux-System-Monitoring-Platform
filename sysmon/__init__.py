"""
sysmon — Linux System Monitoring Toolkit
========================================
A modular, /proc-based system monitor for CPU, memory, disk, and processes.

Quick start:
    from sysmon.cpu    import get_cpu_usage
    from sysmon.memory import get_memory_usage
    from sysmon.disk   import get_disk_space
    from sysmon.process import get_top_processes
"""

__version__  = "1.0.0"
__author__   = "Systems Engineering Team"
__all__ = [
    "cpu",
    "memory",
    "disk",
    "process",
    "logger",
]
