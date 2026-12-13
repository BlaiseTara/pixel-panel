"""Filesystem locations used by Pixel Panel."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# The directory containing the ``pixel_panel`` package.  When installed this is
# ``~/.local/share/pixel-panel/app``.
APP_ROOT = Path(__file__).resolve().parent.parent


def _xdg(env_name: str, fallback: str) -> Path:
    value = os.environ.get(env_name)
    if value:
        return Path(value).expanduser()
    return Path.home() / fallback


def data_dir() -> Path:
    override = os.environ.get("PIXEL_PANEL_HOME")
    if override:
        return Path(override).expanduser()
    return _xdg("XDG_DATA_HOME", ".local/share") / "pixel-panel"


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "pixel-panel"


def config_file() -> Path:
    return config_dir() / "config.toml"


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / "pixel-panel"


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    directory = Path(base) / "pixel-panel" if base else Path("/tmp") / f"pixel-panel-{os.getuid()}"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        directory.chmod(0o700)
    except OSError:
        pass
    return directory


def socket_path() -> Path:
    return runtime_dir() / "panel.sock"


def disabled_marker() -> Path:
    return runtime_dir() / "disabled"


def vendor_dir() -> Path:
    return data_dir() / "vendor" / "scrcpy"


def scrcpy_bin() -> Path | None:
    override = os.environ.get("PIXEL_PANEL_SCRCPY")
    if override:
        return Path(override).expanduser()
    bundled = vendor_dir() / "scrcpy"
    if bundled.is_file():
        return bundled
    found = shutil.which("scrcpy")
    return Path(found) if found else None


def adb_bin() -> Path | None:
    override = os.environ.get("PIXEL_PANEL_ADB")
    if override:
        return Path(override).expanduser()
    bundled = vendor_dir() / "adb"
    if bundled.is_file():
        return bundled
    found = shutil.which("adb")
    return Path(found) if found else None
