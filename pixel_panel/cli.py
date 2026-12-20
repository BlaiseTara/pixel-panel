"""Command line control for Pixel Panel."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import __version__, adb, config, kwin, panel_control, paths, util


def _service_state() -> str:
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", "pixel-panel-watcher.service"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return result.stdout.strip() or result.stderr.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def _udev_rule_present() -> bool:
    return Path("/etc/udev/rules.d/51-pixel-panel.rules").exists()


def _version_of(binary: Path | None, args: list[str]) -> str:
    if binary is None:
        return "not found"
    try:
        result = subprocess.run(
            [str(binary), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        line = (result.stdout or result.stderr).strip().splitlines()
        return line[0] if line else "no output"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"error: {exc}"


def doctor() -> int:
    print(f"Pixel Panel {__version__}")
    print(f"Session: {os.environ.get('XDG_SESSION_TYPE', '?')} / {os.environ.get('XDG_CURRENT_DESKTOP', '?')}")
    print(f"Display: {os.environ.get('DISPLAY', '(unset)')}  Wayland: {os.environ.get('WAYLAND_DISPLAY', '(unset)')}")
    print(f"scrcpy: {paths.scrcpy_bin() or 'not found'}")
    print(f"  {_version_of(paths.scrcpy_bin(), ['--version'])}")
    print(f"adb: {paths.adb_bin() or 'not found'}")
    print(f"  {_version_of(paths.adb_bin(), ['version'])}")

    devices: dict[str, str] = {}
    devices_error: str | None = None
    try:
        devices = adb.devices()
    except adb.AdbError as exc:
        devices_error = str(exc)
    accessible = any(state in ("device", "unauthorized") for state in devices.values())

    if _udev_rule_present():
        rule_status = "installed"
    elif accessible:
        rule_status = "not installed (adb already has access; optional)"
    else:
        rule_status = "not installed (only needed if adb says 'no permissions')"
    print(f"USB udev rule: {rule_status}")
    print(f"Watcher service: {_service_state()}")
    print(f"Config: {paths.config_file()}")
    print(f"Panel socket: {paths.socket_path()} ({'running' if panel_control.running() else 'not running'})")

    if devices_error:
        print(f"adb devices: error: {devices_error}")
    else:
        print("adb devices: " + (", ".join(f"{s}={state}" for s, state in devices.items()) or "none"))

    kwin_ok = kwin.KWin().available()
    print(f"KWin scripting: {'available' if kwin_ok else 'unavailable (docking will not work)'}")
    if not kwin_ok:
        print("  Pixel Panel needs KDE Plasma on Wayland (or X11 KWin) for edge docking.")

    print("\nImports:")
    for module in ("PySide6", "pyudev", "dbus", "Xlib"):
        try:
            __import__(module)
            print(f"  {module}: ok")
        except Exception as exc:
            print(f"  {module}: FAILED ({exc})")

    cfg = config.load()
    print("\nSettings:")
    for field in cfg.__dataclass_fields__:
        print(f"  {field} = {getattr(cfg, field)!r}")
    return 0


def _not_running(command: str) -> int:
    if command in ("toggle", "show", "open"):
        try:
            paths.disabled_marker().unlink(missing_ok=True)
        except OSError:
            pass
        if _service_state() == "active":
            print("Pixel Panel is not running. Asked the watcher to open it when the phone is connected.")
            return 0
        print("Pixel Panel is not running and the watcher service is not active.")
        print("Start it with: systemctl --user start pixel-panel-watcher.service")
        return 1
    if command == "stop":
        try:
            paths.disabled_marker().touch()
        except OSError as exc:
            print(f"Could not write stop marker: {exc}", file=sys.stderr)
            return 1
        print("Pixel Panel will stay closed until the phone is unplugged.")
        return 0
    if command == "hide":
        print("Pixel Panel is not running.")
        return 0
    print("Pixel Panel is not running.")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixel-panel", description="Control the Pixel side panel")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "command",
        nargs="?",
        default="toggle",
        choices=(
            "toggle",
            "show",
            "hide",
            "open",
            "stop",
            "status",
            "settings",
            "doctor",
            "screenshot",
            "send-clipboard",
            "send-image",
            "send-file",
            "browse-files",
            "mic",
            "rotate",
        ),
        help=(
            "toggle (default), show, hide, stop, status, settings, screenshot, send-clipboard, "
            "send-image, send-file, browse-files, mic, rotate, or doctor"
        ),
    )
    parser.add_argument(
        "argument",
        nargs="?",
        help="image/file path for send-image or send-file, or on/off/toggle for mic",
    )
    args = parser.parse_args(argv)

    if args.command == "doctor":
        return doctor()

    if args.command == "settings":
        path = paths.config_file()
        if not path.exists():
            config.write_default(path)
        try:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            print(f"Could not open {path}: {exc}", file=sys.stderr)
            return 1
        return 0

    command = "show" if args.command == "open" else args.command
    if command == "send-image":
        if not args.argument:
            print("Usage: pixel-panel send-image /path/to/image.png", file=sys.stderr)
            return 2
        command = f"{command} {args.argument}"
    elif command == "send-file":
        if not args.argument:
            print("Usage: pixel-panel send-file /path/to/file", file=sys.stderr)
            return 2
        command = f"{command} {args.argument}"
    elif command == "mic":
        command = f"mic {args.argument or 'toggle'}"
    reply = panel_control.send(command)
    if reply is None:
        return _not_running(command)
    if reply.startswith("error"):
        print(reply, file=sys.stderr)
        return 1
    print(reply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
