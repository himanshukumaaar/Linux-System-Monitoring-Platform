#!/usr/bin/env bash
# =============================================================================
#  scripts/health_check.sh
#  system-monitor — Bash Health Check Alert Script
#
#  Reads CPU and memory from /proc (no Python required).
#  Disk checked via df (POSIX standard, available everywhere).
#  Logs alerts and exits non-zero so cron / CI pipelines detect failures.
#
#  Usage:
#      chmod +x scripts/health_check.sh
#      ./scripts/health_check.sh
#      ./scripts/health_check.sh --cpu-threshold 70 --mem-threshold 80
#
#  Cron (every 5 minutes):
#      */5 * * * * /path/to/scripts/health_check.sh >> /var/log/sysmon_health.log 2>&1
# =============================================================================

set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
#  Defaults (overridable via CLI)
# ─────────────────────────────────────────────────────────────────────────────
CPU_THRESHOLD=80
MEM_THRESHOLD=85
DISK_THRESHOLD=90
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${SCRIPT_DIR}/../logs"
LOG_FILE="${LOG_DIR}/health_alerts.log"
NOTIFY=false    # set to true for desktop notify-send alerts

# ─────────────────────────────────────────────────────────────────────────────
#  CLI argument parsing
# ─────────────────────────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --cpu-threshold)   CPU_THRESHOLD="$2";   shift 2 ;;
        --mem-threshold)   MEM_THRESHOLD="$2";   shift 2 ;;
        --disk-threshold)  DISK_THRESHOLD="$2";  shift 2 ;;
        --log-dir)         LOG_DIR="$2";
                           LOG_FILE="${LOG_DIR}/health_alerts.log"; shift 2 ;;
        --notify)          NOTIFY=true;           shift   ;;
        -h|--help)
          echo "Usage: $0 [--cpu-threshold N] [--mem-threshold N] [--disk-threshold N] [--notify]"
          exit 0 ;;
        *) echo "Unknown option: $1"; exit 1 ;;
    esac
done

mkdir -p "$LOG_DIR"
TIMESTAMP=$(date '+%Y-%m-%dT%H:%M:%S')
ALERTS=()
EXIT_CODE=0

# ─────────────────────────────────────────────────────────────────────────────
#  Logging helper
# ─────────────────────────────────────────────────────────────────────────────
log_alert() {
    local level="$1"
    local msg="$2"
    local entry="${TIMESTAMP} | ${level} | ${msg}"
    echo "$entry" | tee -a "$LOG_FILE"

    if [[ "$NOTIFY" == true ]] && command -v notify-send &>/dev/null; then
        notify-send "system-monitor ALERT" "$msg" --urgency=critical 2>/dev/null || true
    fi
}

log_ok() {
    echo "${TIMESTAMP} | OK      | $1" >> "$LOG_FILE"
}

# ─────────────────────────────────────────────────────────────────────────────
#  CPU check — delta from /proc/stat (two snapshots, 1s apart)
#
#  /proc/stat line: cpu user nice system idle iowait irq softirq steal
#  CPU usage = (total - idle) / total × 100  where total = sum of all fields
# ─────────────────────────────────────────────────────────────────────────────
check_cpu() {
    # Read first snapshot
    read -r _ u1 n1 s1 i1 w1 r1 q1 __ < /proc/stat

    sleep 1

    # Read second snapshot
    read -r _ u2 n2 s2 i2 w2 r2 q2 __ < /proc/stat

    local idle1=$(( i1 + w1 ))
    local idle2=$(( i2 + w2 ))
    local total1=$(( u1 + n1 + s1 + i1 + w1 + r1 + q1 ))
    local total2=$(( u2 + n2 + s2 + i2 + w2 + r2 + q2 ))

    local d_idle=$(( idle2  - idle1  ))
    local d_total=$(( total2 - total1 ))

    if [[ $d_total -eq 0 ]]; then
        CPU_PCT=0
    else
        CPU_PCT=$(( 100 * (d_total - d_idle) / d_total ))
    fi

    printf "  %-20s %d%%  (threshold: %d%%)\n" "CPU Usage:" "$CPU_PCT" "$CPU_THRESHOLD"

    if [[ $CPU_PCT -ge $CPU_THRESHOLD ]]; then
        log_alert "WARNING" "CPU usage ${CPU_PCT}% ≥ threshold ${CPU_THRESHOLD}%"
        ALERTS+=("CPU:${CPU_PCT}%")
        EXIT_CODE=1
    else
        log_ok "CPU usage ${CPU_PCT}% — OK"
    fi
}

# ─────────────────────────────────────────────────────────────────────────────
#  Memory check — from /proc/meminfo
#
#  "Used" = MemTotal - MemAvailable  (mirrors what free(1) and htop report)
# ─────────────────────────────────────────────────────────────────────────────
check_memory() {
    local mem_total mem_available

    mem_total=$(    awk '/^MemTotal:/     {print $2}' /proc/meminfo)
    mem_available=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)

    local mem_used=$(( mem_total - mem_available ))
    MEM_PCT=$(( 100 * mem_used / mem_total ))

    local used_mb=$(( mem_used   / 1024 ))
    local total_mb=$(( mem_total / 1024 ))

    printf "  %-20s %d%%  (%d MB / %d MB)  (threshold: %d%%)\n" \
        "Memory Usage:" "$MEM_PCT" "$used_mb" "$total_mb" "$MEM_THRESHOLD"

    if [[ $MEM_PCT -ge $MEM_THRESHOLD ]]; then
        log_alert "WARNING" "Memory usage ${MEM_PCT}% (${used_mb}/${total_mb} MB) ≥ threshold ${MEM_THRESHOLD}%"
        ALERTS+=("MEM:${MEM_PCT}%")
        EXIT_CODE=1
    else
        log_ok "Memory usage ${MEM_PCT}% — OK"
    fi
}

# ─────────────────────────────────────────────────────────────────────────────
#  Disk check — df (POSIX, reliable across all Linux distributions)
# ─────────────────────────────────────────────────────────────────────────────
check_disk() {
    printf "  %-20s\n" "Disk Usage:"

    while IFS= read -r line; do
        local pct mount
        pct=$(  echo "$line" | awk '{gsub(/%/,""); print $5}')
        mount=$(echo "$line" | awk '{print $6}')

        # Skip pseudo / virtual filesystems
        [[ "$mount" == tmpfs* ]] && continue
        [[ -z "$pct" || -z "$mount" ]] && continue

        printf "    %-18s %d%%  (threshold: %d%%)\n" "$mount" "$pct" "$DISK_THRESHOLD"

        if [[ "$pct" -ge "$DISK_THRESHOLD" ]]; then
            log_alert "WARNING" "Disk ${mount} usage ${pct}% ≥ threshold ${DISK_THRESHOLD}%"
            ALERTS+=("DISK:${mount}:${pct}%")
            EXIT_CODE=1
        else
            log_ok "Disk ${mount} usage ${pct}% — OK"
        fi
    done < <(df -h | tail -n +2 | grep -v '^tmpfs\|^udev\|^none\|^overlay')
}

# ─────────────────────────────────────────────────────────────────────────────
#  Top processes by CPU (from /proc/[pid]/stat)
#  Quick single-shot read — no delta, shows instantaneous tick rate.
# ─────────────────────────────────────────────────────────────────────────────
check_top_procs() {
    printf "  %-20s\n" "Top Processes:"
    # Sort by utime+stime (fields 14+15 in /proc/[pid]/stat)
    for pid_dir in /proc/[0-9]*/stat; do
        pid=$(basename "$(dirname "$pid_dir")")
        read -r _ name _ _ _ _ _ _ _ _ _ _ _ utime stime _ < "$pid_dir" 2>/dev/null || continue
        name="${name//[()]/}"
        total=$(( utime + stime ))
        echo "$total $pid $name"
    done 2>/dev/null | sort -rn | head -5 | \
    while read -r ticks pid name; do
        printf "    PID %-6s  %-20s  ticks: %d\n" "$pid" "$name" "$ticks"
    done
}

# ─────────────────────────────────────────────────────────────────────────────
#  Main
# ─────────────────────────────────────────────────────────────────────────────
echo "╔══════════════════════════════════════════════════════════╗"
echo "║  system-monitor Health Check — ${TIMESTAMP}  ║"
echo "╚══════════════════════════════════════════════════════════╝"
echo ""

check_cpu
check_memory
check_disk
echo ""
check_top_procs

echo ""
echo "──────────────────────────────────────────────────────────"

if [[ ${#ALERTS[@]} -eq 0 ]]; then
    echo "  ✔  All systems nominal.  No alerts triggered."
    echo "  Log: ${LOG_FILE}"
else
    echo "  ⚠  ${#ALERTS[@]} alert(s) triggered:"
    for a in "${ALERTS[@]}"; do
        echo "     • ${a}"
    done
    echo "  Log: ${LOG_FILE}"
fi

echo ""
exit $EXIT_CODE
