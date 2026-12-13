#!/usr/bin/env bash
# Pixel Panel installer.
#
#   ./install.sh                 install for the current user
#   ./install.sh --no-sudo       install but don't prompt for the USB udev rule
#   sudo ./install.sh --udev-only  add the USB access rule (one-time)
#   ./install.sh --force         re-download/reinstall
#   ./install.sh --no-start      install but do not enable the watcher service
#
set -euo pipefail

APP_NAME="Pixel Panel"
SCRCPY_VERSION="5.1"
SCRCPY_URL="https://github.com/Genymobile/scrcpy/releases/download/v${SCRCPY_VERSION}/scrcpy-linux-x86_64-v${SCRCPY_VERSION}.tar.gz"
SCRCPY_SHA256="2baf9aa7ce484f23fea9acde48dc9d339a271c04ba36df301a6741ffa96e769e"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
PREFIX="${PIXEL_PANEL_HOME:-$HOME/.local/share/pixel-panel}"
SERVICE_NAME="pixel-panel-watcher.service"
SERVICE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
UDEV_RULE="/etc/udev/rules.d/51-pixel-panel.rules"

FORCE=0
NO_SUDO=0
NO_START=0
UDEV_ONLY=0

usage() {
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        --no-sudo) NO_SUDO=1 ;;
        --no-start) NO_START=1 ;;
        --udev-only) UDEV_ONLY=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; usage >&2; exit 2 ;;
    esac
done

if [[ $UDEV_ONLY -eq 1 ]]; then
    if [[ $EUID -ne 0 ]]; then
        echo "Run this with sudo: sudo $0 --udev-only" >&2
        exit 1
    fi
    install -D -m 0644 "$SCRIPT_DIR/data/51-pixel-panel.rules" "$UDEV_RULE"
    udevadm control --reload-rules
    udevadm trigger --subsystem-match=usb --attr-match=idVendor=18d1 || true
    echo "USB access rule installed."
    exit 0
fi

if [[ $EUID -eq 0 ]]; then
    echo "Run the installer as your normal desktop user, not root." >&2
    echo "The only root step is: sudo $0 --udev-only" >&2
    exit 1
fi

log() { printf '\n\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

log "Installing $APP_NAME into $PREFIX"

# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------
command -v python3 >/dev/null || die "python3 is required"
command -v curl >/dev/null || die "curl is required"
command -v tar >/dev/null || die "tar is required"
command -v systemctl >/dev/null || die "systemd is required"

if ! python3 - <<'PY' >/dev/null 2>&1
import PySide6, pyudev, dbus
PY
then
    warn "Python dependencies are missing."
    echo "Install them with:"
    echo "  sudo dnf install python3-pyside6 python3-pyudev python3-dbus"
    die "Install the packages above, then re-run this installer."
fi

if [[ "${XDG_CURRENT_DESKTOP:-}" != *KDE* && "${XDG_CURRENT_DESKTOP:-}" != *Plasma* ]]; then
    warn "Pixel Panel currently docks windows with KWin (KDE Plasma)."
    warn "It will run, but the automatic edge docking will not work on this desktop."
fi

if systemctl --user is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
    log "Stopping the running watcher"
    systemctl --user stop "$SERVICE_NAME" || true
fi

# ---------------------------------------------------------------------------
# Application files
# ---------------------------------------------------------------------------
mkdir -p "$PREFIX" "$PREFIX/bin" "$PREFIX/vendor"
rm -rf "$PREFIX/app"
mkdir -p "$PREFIX/app"
cp -a "$SCRIPT_DIR/pixel_panel" "$PREFIX/app/"
find "$PREFIX/app" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true

log "Creating Python environment"
if [[ ! -x "$PREFIX/venv/bin/python" || $FORCE -eq 1 ]]; then
    rm -rf "$PREFIX/venv"
    python3 -m venv --system-site-packages "$PREFIX/venv"
fi
"$PREFIX/venv/bin/pip" install --quiet --disable-pip-version-check -r "$SCRIPT_DIR/requirements.txt"

# ---------------------------------------------------------------------------
# scrcpy + adb bundle
# ---------------------------------------------------------------------------
if [[ ! -x "$PREFIX/vendor/scrcpy/scrcpy" || ! -f "$PREFIX/vendor/scrcpy/scrcpy-server" || $FORCE -eq 1 ]]; then
    log "Downloading scrcpy ${SCRCPY_VERSION} (includes adb)"
    TMPDIR_DL="$(mktemp -d "${TMPDIR:-/tmp}/pixel-panel.XXXXXX")"
    trap 'rm -rf "$TMPDIR_DL"' EXIT
    curl -fL --retry 3 --connect-timeout 20 -o "$TMPDIR_DL/scrcpy.tar.gz" "$SCRCPY_URL"
    echo "$SCRCPY_SHA256  $TMPDIR_DL/scrcpy.tar.gz" | sha256sum -c -
    tar -xzf "$TMPDIR_DL/scrcpy.tar.gz" -C "$TMPDIR_DL"
    rm -rf "$PREFIX/vendor/scrcpy"
    mkdir -p "$PREFIX/vendor/scrcpy"
    cp -a "$TMPDIR_DL"/scrcpy-linux-x86_64-v${SCRCPY_VERSION}/. "$PREFIX/vendor/scrcpy/"
    chmod +x "$PREFIX/vendor/scrcpy/scrcpy" "$PREFIX/vendor/scrcpy/adb"
else
    log "Using existing scrcpy in $PREFIX/vendor/scrcpy"
fi

# ---------------------------------------------------------------------------
# Launchers
# ---------------------------------------------------------------------------
cat > "$PREFIX/bin/pixel-panel" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
PREFIX="${PIXEL_PANEL_HOME:-$HOME/.local/share/pixel-panel}"
export PIXEL_PANEL_HOME="$PREFIX"
export PYTHONPATH="$PREFIX/app${PYTHONPATH:+:$PYTHONPATH}"
export PATH="$PREFIX/vendor/scrcpy:$PREFIX/venv/bin:$PATH"
exec "$PREFIX/venv/bin/python" -m pixel_panel.cli "$@"
EOF

cat > "$PREFIX/bin/pixel-panel-watcher" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
PREFIX="${PIXEL_PANEL_HOME:-$HOME/.local/share/pixel-panel}"
export PIXEL_PANEL_HOME="$PREFIX"
export PYTHONPATH="$PREFIX/app${PYTHONPATH:+:$PYTHONPATH}"
export PATH="$PREFIX/vendor/scrcpy:$PREFIX/venv/bin:$PATH"
exec "$PREFIX/venv/bin/python" -m pixel_panel.watcher "$@"
EOF

chmod +x "$PREFIX/bin/pixel-panel" "$PREFIX/bin/pixel-panel-watcher"

mkdir -p "$HOME/.local/bin"
ln -sfn "$PREFIX/bin/pixel-panel" "$HOME/.local/bin/pixel-panel"
ln -sfn "$PREFIX/bin/pixel-panel-watcher" "$HOME/.local/bin/pixel-panel-watcher"

# ---------------------------------------------------------------------------
# Default config and desktop entry
# ---------------------------------------------------------------------------
CONFIG_PATH="${XDG_CONFIG_HOME:-$HOME/.config}/pixel-panel/config.toml"
if [[ ! -f "$CONFIG_PATH" ]]; then
    mkdir -p "$(dirname "$CONFIG_PATH")"
    PYTHONPATH="$PREFIX/app" "$PREFIX/venv/bin/python" - <<'PY'
from pixel_panel import config
config.write_default()
PY
fi

mkdir -p "$APPLICATIONS_DIR"
cat > "$APPLICATIONS_DIR/pixel-panel.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Pixel Panel
Comment=Show or hide the connected phone's side panel
Exec=$HOME/.local/bin/pixel-panel toggle
Icon=smartphone
Terminal=false
Categories=Utility;
Keywords=android;phone;mirror;scrcpy;pixel;
EOF
command -v update-desktop-database >/dev/null && update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true

# ---------------------------------------------------------------------------
# Watcher service
# ---------------------------------------------------------------------------
mkdir -p "$SERVICE_DIR"
SERVICE_FILE="$SERVICE_DIR/$SERVICE_NAME"
cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=Pixel Panel watcher
After=graphical-session.target
PartOf=graphical-session.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=simple
Environment=PIXEL_PANEL_HOME=$PREFIX
Environment=PYTHONUNBUFFERED=1
ExecStart=$PREFIX/bin/pixel-panel-watcher
Restart=on-failure
RestartSec=3
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
EOF

if [[ $NO_START -eq 0 ]]; then
    log "Enabling the watcher service"
    systemctl --user daemon-reload
    if systemctl --user enable --now "$SERVICE_NAME"; then
        sleep 0.7
        if ! systemctl --user is-active --quiet "$SERVICE_NAME"; then
            warn "The watcher did not stay running. Check: journalctl --user -u $SERVICE_NAME -n 50"
        fi
    else
        warn "Could not enable the systemd user service."
        mkdir -p "$AUTOSTART_DIR"
        cat > "$AUTOSTART_DIR/pixel-panel-watcher.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Pixel Panel Watcher
Exec=$PREFIX/bin/pixel-panel-watcher
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
        warn "Added an autostart entry instead; it will start after your next login."
    fi
fi

# ---------------------------------------------------------------------------
# USB access rule
# ---------------------------------------------------------------------------
ADB_ACCESS=0
if timeout 5 "$PREFIX/vendor/scrcpy/adb" devices 2>/dev/null | grep -qE '[[:space:]](device|unauthorized)[[:space:]]*$'; then
    ADB_ACCESS=1
fi

if [[ ! -f "$UDEV_RULE" ]]; then
    if [[ $ADB_ACCESS -eq 1 ]]; then
        log "adb already has USB access"
        echo "This system already gives adb permission to the phone, so the"
        echo "Pixel Panel udev rule is optional. Install it only if adb ever"
        echo "reports 'no permissions':"
        echo "  sudo $SCRIPT_DIR/install.sh --udev-only"
    else
        log "USB access rule is not installed"
        echo "Android's adb needs permission to open the Pixel's USB device."
        if [[ $NO_SUDO -eq 0 && -t 0 && -t 1 ]]; then
            read -r -p "Install the rule now? It needs sudo. [Y/n] " reply || reply=""
            case "${reply:-Y}" in
                [yY]|[yY][eE][sS]|"")
                    if sudo "$SCRIPT_DIR/install.sh" --udev-only; then
                        # Drop any adb server started with the old permissions.
                        if [[ -x "$PREFIX/vendor/scrcpy/adb" ]]; then
                            "$PREFIX/vendor/scrcpy/adb" kill-server >/dev/null 2>&1 || true
                        fi
                    else
                        warn "Could not install the USB rule."
                    fi
                    ;;
                *) warn "Skipped the USB rule. Run: sudo $SCRIPT_DIR/install.sh --udev-only" ;;
            esac
        else
            warn "Skipped the USB rule. Run: sudo $SCRIPT_DIR/install.sh --udev-only"
        fi
    fi
else
    log "USB access rule already installed"
fi

# ---------------------------------------------------------------------------
# Done
# ---------------------------------------------------------------------------
log "Installed"
cat <<EOF

Next steps on the Pixel 10:
  1. Settings → About phone → tap "Build number" 7 times.
  2. Settings → System → Developer options → enable "USB debugging".
  3. Plug the phone into this computer and unlock it.
  4. Approve the "Allow USB debugging?" prompt.

Then the panel should pop out automatically. Click the little handle at the
right edge to hide or show it, or right-click it for more options.

Useful commands:
  pixel-panel doctor              # diagnose setup
  pixel-panel toggle              # show/hide the panel
  pixel-panel stop                # keep it closed until unplugged
  journalctl --user -u $SERVICE_NAME -f
  systemctl --user restart $SERVICE_NAME
  $CONFIG_PATH

Optional keyboard shortcut:
  System Settings → Shortcuts → Add New → Command
  Command: $HOME/.local/bin/pixel-panel toggle
EOF
