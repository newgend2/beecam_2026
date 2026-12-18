#!/usr/bin/env bash
set -euo pipefail
trap 'echo "ERROR: offline update failed at line ${LINENO}: ${BASH_COMMAND}" >&2' ERR

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REMOTE_USER="pi"
REMOTE_SETUP="/home/pi/setup"
REMOTE_DATA_ROOT="/home/pi/data"
SSH_CONTROL_DIR=""
SSH_CONTROL_PATH=""
BOMBUS_MODEL_DIR="${SCRIPT_DIR}/beecam/camera/packerout/insect_r7_roi3040"
BOMBUS_MODEL_RPK="${BOMBUS_MODEL_DIR}/network.rpk"
BOMBUS_MODEL_LABELS="${BOMBUS_MODEL_DIR}/labels.txt"

usage() {
    cat <<'USAGE'
Usage:
  ./offline_update.sh [options] [camera-hostname]

Options:
  -h, --help               Show this help.

This update replaces BeeCam runtime scripts, model assets, service files, /home/pi/data/configs,
and /boot/firmware config.txt/cmdline.txt (CMA + coherent_pool) from this repo. Boot-config
changes take effect on the next reboot / Witty Pi power cycle.
USAGE
}

die() {
    echo "Error: $*" >&2
    exit 1
}

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || die "'$1' is required but was not found."
}

require_nonempty_file() {
    [[ -s "$1" ]] || die "Missing or empty required file: $1"
}

normalize_host() {
    local host="$1"
    host="${host#${REMOTE_USER}@}"
    host="${host%.local}"
    host="${host//[[:space:]]/}"
    [[ -n "$host" ]] || die "No camera hostname provided."
    printf '%s.local\n' "$host"
}

cleanup_ssh_control() {
    if [[ -n "$SSH_CONTROL_PATH" ]]; then
        ssh -S "$SSH_CONTROL_PATH" -O exit "$REMOTE" >/dev/null 2>&1 || true
    fi
    if [[ -n "$SSH_CONTROL_DIR" ]]; then
        rm -rf "$SSH_CONTROL_DIR"
    fi
}

start_ssh_control_master() {
    SSH_CONTROL_DIR="$(mktemp -d)"
    SSH_CONTROL_PATH="${SSH_CONTROL_DIR}/ssh_mux"
    trap cleanup_ssh_control EXIT

    echo
    echo "==> Opening SSH connection"
    ssh -M -N -f \
        -o ControlPath="$SSH_CONTROL_PATH" \
        -o ControlPersist=10m \
        "$REMOTE"
}

ssh_reuse() {
    ssh -o ControlPath="$SSH_CONTROL_PATH" "$REMOTE" "$@"
}

need_cmd rsync
need_cmd ssh

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --*)
            die "Unknown option: $1"
            ;;
        *)
            if [[ "${CAM_HOST:-}" != "" ]]; then
                die "Usage: ./offline_update.sh [options] [camera-hostname]"
            fi
            CAM_HOST="$1"
            shift
            ;;
    esac
done

require_nonempty_file "$BOMBUS_MODEL_RPK"
require_nonempty_file "$BOMBUS_MODEL_LABELS"

if [[ "${CAM_HOST:-}" == "" ]]; then
    read -r -p "Camera hostname, e.g. cam17: " CAM_HOST
fi

REMOTE_HOST="$(normalize_host "$CAM_HOST")"
REMOTE="${REMOTE_USER}@${REMOTE_HOST}"

echo
echo "Camera: ${REMOTE}"
echo "Source: ${SCRIPT_DIR}/"
echo "Target: ${REMOTE}:${REMOTE_SETUP}/"
echo "Configs: will replace ${REMOTE_DATA_ROOT}/configs from this repo"
echo "Boot:    will apply config.txt (CMA) + cmdline.txt (coherent_pool); reboot / Witty Pi cycle to take effect"
echo
read -r -p "Proceed with offline update? [y/N] " confirm
case "$confirm" in
    [Yy]) ;;
    *) echo "Aborted."; exit 0 ;;
esac

start_ssh_control_master

echo
echo "==> Checking camera rootfs data directories"
if ! ssh_reuse 'test -d /home/pi/data && test -w /home/pi/data && test -d /home/pi/data/configs && test -d /home/pi/data/images_and_labels && test -d /home/pi/data/logs'; then
    die "Remote ${REMOTE_DATA_ROOT} is missing required BeeCam folders on ${REMOTE}. Run the BeeCam installer or data initializer first."
fi

echo
echo "==> Syncing repo to camera"
# Keep archived/rebuild-only model files on the field laptop.
rsync -az --delete \
    -e "ssh -o ControlPath=${SSH_CONTROL_PATH}" \
    --exclude='.git/' \
    --exclude='beecam/camera/__pycache__/' \
    --exclude='beecam/camera/packerout/bombus_model_v1/network.rpk.letterbox.bak' \
    --exclude='beecam/camera/packerout/bombus_model_v1/packerOut.zip' \
    "${SCRIPT_DIR}/" "${REMOTE}:${REMOTE_SETUP}/"

echo
echo "==> Running runtime updater on camera"
runtime_args=(--restart)
printf -v runtime_args_q ' %q' "${runtime_args[@]}"
ssh_reuse "cd ${REMOTE_SETUP} && chmod +x scripts/beecam-update-runtime.sh && scripts/beecam-update-runtime.sh${runtime_args_q}"

echo
echo "==> Rebooting ${REMOTE} to apply boot-config (CMA/coherent_pool) changes"
# reboot drops the SSH connection, so the command returns non-zero; ignore that.
ssh_reuse "sudo reboot" || true
echo "Reboot command sent; SSH will drop and the camera returns on its next boot."

echo
echo "Offline update complete for ${REMOTE}."
