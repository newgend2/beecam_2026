#!/usr/bin/env bash
# Runs at every boot (beecam-clock-sync.service). If the Pi gets network time
# (WiFi or Ethernet) within a few minutes, copy it to the DS3231 and Witty Pi
# clocks and re-arm the Witty Pi schedule from the corrected time.
#
# This matters on a brand-new build: the RTC starts unset, so the first boot
# would otherwise compute the on/off schedule from a wrong clock. Without any
# network it simply gives up after WAIT_SECONDS and changes nothing.
set -uo pipefail

WAIT_SECONDS="${BEECAM_CLOCK_WAIT_SECONDS:-300}"
WITTYPI_DIR="/home/pi/wittypi"
LOG="/home/pi/data/logs/clock_sync.log"

mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] clock-sync: $*"; }

log "waiting up to ${WAIT_SECONDS}s for network time"
timedatectl set-ntp true 2>/dev/null || true
synced=0
for ((i = 0; i < WAIT_SECONDS; i += 5)); do
    if [[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" == "yes" ]]; then
        synced=1
        break
    fi
    sleep 5
done

if [[ "$synced" != "1" ]]; then
    log "no network time; leaving clocks and schedule unchanged"
    exit 0
fi

log "network time is $(date '+%Y-%m-%d %H:%M:%S %Z')"
if hwclock --systohc; then
    log "wrote time to DS3231"
else
    log "WARNING: could not write DS3231 (is the RTC connected?)"
fi

if [[ -r "${WITTYPI_DIR}/utilities.sh" ]]; then
    # shellcheck disable=SC1091
    . "${WITTYPI_DIR}/utilities.sh"
    if system_to_rtc; then
        log "wrote time to Witty Pi RTC"
    else
        log "WARNING: could not write Witty Pi RTC"
    fi
    if [[ -x "${WITTYPI_DIR}/beforeScript.sh" && -x "${WITTYPI_DIR}/runScript.sh" ]]; then
        log "re-arming Witty Pi schedule"
        "${WITTYPI_DIR}/beforeScript.sh" || log "WARNING: beforeScript.sh failed"
        "${WITTYPI_DIR}/runScript.sh" || log "WARNING: runScript.sh failed"
    fi
else
    log "Witty Pi software not found; skipped Witty Pi clock and schedule"
fi
log "done"
