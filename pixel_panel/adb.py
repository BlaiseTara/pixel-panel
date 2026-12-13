"""Small helpers around adb."""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

from . import paths

log = logging.getLogger(__name__)


class AdbError(RuntimeError):
    pass


def _adb() -> Path:
    binary = paths.adb_bin()
    if binary is None:
        raise AdbError("adb was not found")
    return binary


def run(serial: str | None, args: list[str], timeout: float = 8.0) -> str:
    command = [str(_adb())]
    if serial:
        command += ["-s", serial]
    command += args
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AdbError(str(exc)) from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip()
        raise AdbError(message or f"adb exited with {result.returncode}")
    return result.stdout


def parse_devices(output: str) -> dict[str, str]:
    devices: dict[str, str] = {}
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        match = re.match(r"^(\S+)\s+(.+)$", line)
        if match:
            state = match.group(2).strip()
            first = state.split(maxsplit=1)[0] if state else ""
            if first in {
                "device",
                "unauthorized",
                "offline",
                "authorizing",
                "connecting",
                "recovery",
                "sideload",
                "bootloader",
                "host",
            }:
                state = first
            devices[match.group(1)] = state
    return devices


def devices() -> dict[str, str]:
    return parse_devices(run(None, ["devices"]))


def parse_wm_size(output: str) -> tuple[int, int] | None:
    override = re.findall(r"Override size:\s*(\d+)x(\d+)", output)
    physical = re.findall(r"Physical size:\s*(\d+)x(\d+)", output)
    for match in (override, physical):
        if match:
            return int(match[-1][0]), int(match[-1][1])
    return None


def parse_current_display_size(output: str) -> tuple[int, int] | None:
    match = re.search(r"\bcur=(\d+)x(\d+)", output)
    if not match:
        return None
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        return None
    return width, height


def parse_rotation(output: str) -> int | None:
    match = re.search(r"SurfaceOrientation:\s*([0-3])", output)
    return int(match.group(1)) if match else None


def display_size(serial: str) -> tuple[int, int]:
    """Return the phone's current display size in pixels."""

    try:
        current = parse_current_display_size(
            run(serial, ["shell", "dumpsys", "window", "displays"], timeout=6)
        )
        if current:
            return current
    except AdbError as exc:
        log.debug("Could not read current display size: %s", exc)

    try:
        size = parse_wm_size(run(serial, ["shell", "wm", "size"], timeout=6))
        if size:
            width, height = size
            try:
                rotation = parse_rotation(run(serial, ["shell", "dumpsys", "input"], timeout=6))
            except AdbError:
                rotation = 0
            if rotation in (1, 3):
                width, height = height, width
            return width, height
    except AdbError as exc:
        log.debug("Could not read wm size: %s", exc)

    log.warning("Falling back to 1080x2424 for the phone screen size")
    return 1080, 2424


def kill_server() -> None:
    try:
        run(None, ["kill-server"], timeout=4)
    except AdbError:
        pass
