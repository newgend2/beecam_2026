#!/usr/bin/env bash
# BeeCam one-command installer (student build).
#
# On a freshly imaged Raspberry Pi OS (Legacy, 64-bit) Lite card, logged in as
# user "pi" over ssh, run:
#
#   curl -sSL https://raw.githubusercontent.com/newgend2/beecam_2026/student-install/bootstrap.sh | bash
#
# It installs everything into ~/setup, ~/beecam, ~/wittypi and ~/data, then
# reboots. Reconnect with ssh about a minute later and run: beecam-status
set -euo pipefail

main() {
    local branch="${BEECAM_BRANCH:-student-install}"
    local repo="${BEECAM_REPO:-https://github.com/newgend2/beecam_2026.git}"
    local setup="/home/pi/setup"

    if [[ "$(id -un)" != "pi" ]]; then
        echo "Please log in as the user 'pi' (not root, no sudo) and run this again." >&2
        exit 1
    fi
    if ! curl -sSfI https://github.com >/dev/null 2>&1; then
        echo "This Pi cannot reach github.com. Check its WiFi/network connection and try again." >&2
        exit 1
    fi

    echo "==> BeeCam install (branch ${branch}). This takes about 15-25 minutes on a Pi Zero 2 W."
    sudo apt-get update
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y git

    if [[ -d "${setup}/.git" ]]; then
        echo "==> Updating existing ${setup}"
        git -C "$setup" fetch origin "$branch"
        git -C "$setup" checkout "$branch"
        git -C "$setup" pull --ff-only origin "$branch"
    else
        git clone --branch "$branch" --single-branch "$repo" "$setup"
    fi

    cd "$setup"
    chmod +x beecam_install.sh scripts/*.sh scripts/beecam-* 2>/dev/null || true
    ./beecam_install.sh --skip-apt-update </dev/null

    echo
    echo "=================================================================="
    echo " BeeCam installed. The Pi will now reboot to turn on I2C and the"
    echo " camera service. Your ssh session will close."
    echo
    echo " In about a minute reconnect:   ssh pi@$(hostname).local"
    echo " then check everything with:    beecam-status"
    echo "=================================================================="
    if [[ "${BEECAM_NO_REBOOT:-0}" != "1" ]]; then
        sleep 5
        sudo reboot
    fi
}

# Everything runs from main() so a partial download can't run half a script.
main "$@"
