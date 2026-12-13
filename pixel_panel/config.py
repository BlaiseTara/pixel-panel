"""Configuration handling for Pixel Panel."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger(__name__)

DEFAULT_CONFIG = """\
# Pixel Panel configuration
#
# Changes are picked up the next time the panel opens (unplug/replug the
# phone, or run: systemctl --user restart pixel-panel-watcher).

# Width of the phone panel in desktop pixels (it scales down if needed).
panel_width = 420

# Maximum fraction of the screen height the panel may use.
panel_height_fraction = 0.92

# The little clickable handle attached to the panel.
tab_width = 32
tab_height = 280

# Open the panel automatically when the phone is plugged in.
start_open = true

# Play the phone's audio through the computer.
audio = true

# Keep the phone awake while it is plugged in.
stay_awake = true

# Turn the phone's physical screen off while mirroring (saves battery, but
# you then control it only from the panel).
turn_screen_off = false

# Show the panel on every virtual desktop.
all_desktops = true

# Keep the mirror fixed when apps/phone rotate the screen.  Use the rotate
# button on the handle to turn the mirrored view manually.
lock_orientation = true

# Which screen to use: "primary" or an output name from `kscreen-doctor -o`.
screen = "primary"

# Extra arguments passed to scrcpy, for example:
# scrcpy_args = ["--max-fps=60", "--video-codec=h265"]
scrcpy_args = []

# Also stop the adb server when the phone is unplugged.  Leave this off if
# you use adb for Android development.
stop_adb_on_unplug = false

# Mirror phone notifications to desktop notifications while the panel is open.
mirror_notifications = true
"""


@dataclass(frozen=True)
class Config:
    panel_width: int = 420
    panel_height_fraction: float = 0.92
    tab_width: int = 32
    tab_height: int = 280
    start_open: bool = True
    audio: bool = True
    stay_awake: bool = True
    turn_screen_off: bool = False
    all_desktops: bool = True
    lock_orientation: bool = True
    screen: str = "primary"
    scrcpy_args: tuple[str, ...] = ()
    stop_adb_on_unplug: bool = False
    mirror_notifications: bool = True


def _sanitize(values: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    known = {field.name for field in fields(Config)}

    for key, value in values.items():
        if key not in known:
            log.warning("Ignoring unknown config key: %s", key)
            continue
        clean[key] = value

    def as_int(key: str, low: int, high: int) -> None:
        if key not in clean:
            return
        try:
            clean[key] = max(low, min(high, int(clean[key])))
        except (TypeError, ValueError):
            log.warning("Invalid value for %s; using default", key)
            del clean[key]

    def as_float(key: str, low: float, high: float) -> None:
        if key not in clean:
            return
        try:
            clean[key] = max(low, min(high, float(clean[key])))
        except (TypeError, ValueError):
            log.warning("Invalid value for %s; using default", key)
            del clean[key]

    as_int("panel_width", 240, 1200)
    as_float("panel_height_fraction", 0.4, 1.0)
    as_int("tab_width", 24, 64)
    as_int("tab_height", 280, 400)

    for key in ("start_open", "audio", "stay_awake", "turn_screen_off", "all_desktops", "lock_orientation", "stop_adb_on_unplug", "mirror_notifications"):
        if key in clean and not isinstance(clean[key], bool):
            log.warning("Invalid value for %s; using default", key)
            del clean[key]

    if "screen" in clean and not isinstance(clean["screen"], str):
        del clean["screen"]

    if "scrcpy_args" in clean:
        args = clean["scrcpy_args"]
        if isinstance(args, list) and all(isinstance(arg, str) for arg in args):
            clean["scrcpy_args"] = tuple(args)
        else:
            log.warning("scrcpy_args must be a list of strings; ignoring")
            del clean["scrcpy_args"]

    return clean


def load(path: Path | None = None) -> Config:
    config_path = path or paths.config_file()
    values: dict[str, Any] = {}
    try:
        with config_path.open("rb") as handle:
            values = tomllib.load(handle)
    except FileNotFoundError:
        log.info("No config at %s; using defaults", config_path)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.warning("Could not read %s (%s); using defaults", config_path, exc)

    if not isinstance(values, dict):
        values = {}
    return replace(Config(), **_sanitize(values))


def write_default(path: Path | None = None, force: bool = False) -> Path:
    target = path or paths.config_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not force:
        return target
    target.write_text(DEFAULT_CONFIG, encoding="utf-8")
    return target
