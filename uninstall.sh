#!/bin/bash
# Removes the app: sudo /opt/steamdeck-controller/uninstall.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi
home=$(getent passwd "${SUDO_USER:-deck}" | cut -d: -f6)

timeout 30 /opt/steamdeck-controller/sdcontroller-cli off >/dev/null 2>&1 || true
systemctl disable --now steamdeck-controller 2>/dev/null || true
rm -f /etc/systemd/system/steamdeck-controller.service \
    /etc/atomic-update.conf.d/steamdeck-controller.conf \
    /etc/steamdeck-controller.conf \
    "$home/.local/share/applications/steamdeck-controller.desktop" \
    "$home/.local/bin/sdcontroller"
rm -rf /opt/steamdeck-controller /var/lib/steamdeck-controller
systemctl daemon-reload
echo "Removed. If the app is still in your Steam library, remove it there."
