"""Logging, notifications, and process environment helpers."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from . import paths

log = logging.getLogger(__name__)


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose or os.environ.get("PIXEL_PANEL_DEBUG") else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def notify(title: str, body: str, key: str = "default", urgency: str = "normal") -> None:
    binary = shutil.which("notify-send")
    if not binary:
        log.info("Notification: %s — %s", title, body)
        return
    command = [
        binary,
        "--app-name=Pixel Panel",
        "--icon=smartphone",
        f"--urgency={urgency}",
        f"--hint=string:x-canonical-private-synchronous:pixel-panel-{key}",
        title,
        body,
    ]
    try:
        subprocess.run(command, capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.debug("notify-send failed: %s", exc)


def process_env(extra_dirs: list[Path | None] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    path_parts = [str(Path.home() / ".local" / "bin")]
    for directory in extra_dirs or []:
        if directory:
            path_parts.append(str(directory))
    current = env.get("PATH")
    if current:
        path_parts.append(current)
    env["PATH"] = os.pathsep.join(path_parts)
    return env
