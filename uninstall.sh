#!/usr/bin/env bash
# Remove Pixel Panel.  Your config is kept unless --purge is given.
set -euo pipefail

PREFIX="${PIXEL_PANEL_HOME:-$HOME/.local/share/pixel-panel}"
SERVICE_NAME="pixel-panel-watcher.service"
SERVICE_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$SERVICE_NAME"
AUTOSTART_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/pixel-panel-watcher.desktop"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/pixel-panel.desktop"
UDEV_RULE="/etc/udev/rules.d/51-pixel-panel.rules"

PURGE=0
for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        -h|--help) echo "Usage: $0 [--purge]"; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
rm -f "$SERVICE_FILE" "$AUTOSTART_FILE" "$DESKTOP_FILE"
systemctl --user daemon-reload 2>/dev/null || true

for link in "$HOME/.local/bin/pixel-panel" "$HOME/.local/bin/pixel-panel-watcher"; do
    if [[ -L "$link" ]]; then
        target="$(readlink -f "$link")"
        if [[ "$target" == "$PREFIX"/* ]]; then
            rm -f "$link"
        fi
    fi
done

rm -rf "$PREFIX"

if [[ $PURGE -eq 1 ]]; then
    rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/pixel-panel"
    rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/pixel-panel"
fi

if [[ -f "$UDEV_RULE" ]]; then
    echo
    echo "The USB access rule is still installed. Remove it with:"
    echo "  sudo rm '$UDEV_RULE' && sudo udevadm control --reload-rules"
fi

echo "Pixel Panel removed."
