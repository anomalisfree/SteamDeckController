#!/bin/bash
# Installs or updates Steam Deck Controller. Run it as the normal user:
#   curl -fsSL https://github.com/anomalisfree/SteamDeckController/releases/latest/download/get.sh | bash
set -euo pipefail

# The braces make bash read everything before it runs anything.
{
    url=https://github.com/anomalisfree/SteamDeckController/releases/latest/download/steamdeck-controller.tar.gz

    if [[ $EUID -eq 0 ]]; then
        echo "Run this without sudo. It asks for your password when it needs it." >&2
        exit 1
    fi
    if ! grep -qsE "Jupiter|Galileo" /sys/class/dmi/id/product_name; then
        echo "This is not a Steam Deck." >&2
        exit 1
    fi

    folder=$(mktemp -d)
    trap 'rm -rf "$folder"' EXIT
    echo "Downloading Steam Deck Controller..."
    curl -fL --progress-bar "$url" -o "$folder/app.tar.gz"
    tar -xzf "$folder/app.tar.gz" -C "$folder"

    # A new Deck has no password, and sudo does not work without one.
    if [[ $(passwd -S 2>/dev/null | cut -d' ' -f2) == NP ]]; then
        echo
        echo "Your Deck has no password yet. Choose one now and remember it."
        echo "Nothing appears on the screen while you type."
        passwd < /dev/tty
    fi
    echo
    echo "Enter your Deck password to install. Nothing appears while you type."
    sudo bash "$folder/steamdeck-controller/install.sh" < /dev/tty
    exit
}
