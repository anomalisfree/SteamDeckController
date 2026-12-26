#!/bin/bash
# Installs on a Steam Deck: sudo ./install.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi
cd "$(dirname "$(readlink -f "$0")")"

target=/opt/steamdeck-controller
owner=${SUDO_USER:-deck}
home=$(getent passwd "$owner" | cut -d: -f6)

if [[ -x $target/sdcontroller-cli ]]; then
    # Version 1.0.0 needs a minute to stop while Bluetooth is on
    timeout 30 "$target/sdcontroller-cli" off >/dev/null 2>&1 || true
fi
systemctl stop steamdeck-controller 2>/dev/null || true

# Everything here belongs to root, because a root service runs it.
rm -rf "$target"
install -d -m 755 "$target/sdcontroller" "$target/assets"
install -m 644 sdcontroller/*.py "$target/sdcontroller/"
install -m 644 assets/*.png "$target/assets/"
cat > "$target/sdcontroller-cli" <<'CLI'
#!/bin/sh
cd /opt/steamdeck-controller && exec /usr/bin/python3 -m sdcontroller "$@"
CLI
chmod 755 "$target/sdcontroller-cli"
install -m 755 uninstall.sh "$target/uninstall.sh"
python3 -m compileall -q "$target/sdcontroller"

if [[ ! -e /etc/steamdeck-controller.conf ]]; then
    sed "s/^user = .*/user = $owner/" packaging/steamdeck-controller.conf \
        > /etc/steamdeck-controller.conf
    chmod 644 /etc/steamdeck-controller.conf
fi
install -m 644 packaging/steamdeck-controller.service /etc/systemd/system/

# Files in /etc that SteamOS must keep when it updates
if [[ -d /etc/atomic-update.conf.d ]]; then
    printf '%s\n' /etc/steamdeck-controller.conf \
        /etc/systemd/system/steamdeck-controller.service \
        /etc/systemd/system/multi-user.target.wants/steamdeck-controller.service \
        /etc/atomic-update.conf.d/steamdeck-controller.conf \
        > /etc/atomic-update.conf.d/steamdeck-controller.conf
fi

install -d -o "$owner" -g "$owner" "$home/.local/share/applications" "$home/.local/bin"
install -m 644 -o "$owner" -g "$owner" packaging/steamdeck-controller.desktop \
    "$home/.local/share/applications/"
ln -sfn "$target/sdcontroller-cli" "$home/.local/bin/sdcontroller"

systemctl daemon-reload
systemctl enable steamdeck-controller
sync  # a crash in the next seconds would leave empty files
systemctl start steamdeck-controller

runuser -u "$owner" -- env HOME="$home" XDG_RUNTIME_DIR="/run/user/$(id -u "$owner")" \
    DISPLAY="${DISPLAY:-:0}" "$target/sdcontroller-cli" steam || true

echo
echo "Done. Open Steam Deck Controller from the application menu or your Steam library."
echo "New artwork appears in the library after Steam restarts."
if [[ -z $(ls /sys/class/udc 2>/dev/null) ]]; then
    echo
    echo "Bluetooth is ready. For a USB cable, first change one setting in the Deck's BIOS:"
    echo "USB Dual Role Device = DRD (see README)."
fi
