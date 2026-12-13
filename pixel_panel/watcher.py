"""Lightweight always-on watcher for a connected Pixel.

It uses udev (via pyudev) to notice the phone and only talks to adb while a
Google USB device is actually attached.
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pyudev

from . import adb, config, panel_control, paths, util

log = logging.getLogger(__name__)

GOOGLE_VENDOR_ID = "18d1"
ADB_POLL_INTERVAL = 1.0
RESTART_DELAY = 4.0
MAX_START_FAILURES = 3


class Watcher:
    def __init__(self) -> None:
        self.cfg = config.load()
        self.context = pyudev.Context()
        self.monitor = None
        try:
            monitor = pyudev.Monitor.from_netlink(self.context)
            monitor.filter_by(subsystem="usb")
            monitor.start()
            self.monitor = monitor
        except Exception as exc:
            log.warning("udev monitoring is unavailable (%s); falling back to polling", exc)

        self.panel: subprocess.Popen | None = None
        self.panel_started = 0.0
        self.attached = False
        self.attached_at = 0.0
        self.serials: list[str] = []
        self.last_adb_check = 0.0
        self.last_start = 0.0
        self.start_failures = 0
        self.missing_since: float | None = None
        self.notify_key = ""
        self.notify_at = 0.0
        self.stopping = False
        self.last_state: str | None = None

        try:
            paths.disabled_marker().unlink(missing_ok=True)
        except OSError:
            pass

    # -- phone detection ----------------------------------------------

    def _google_devices(self) -> list:
        found = []
        try:
            devices = self.context.list_devices(subsystem="usb")
        except Exception as exc:
            log.debug("Could not enumerate USB devices: %s", exc)
            return found
        for device in devices:
            vendor_id = (device.get("ID_VENDOR_ID") or "").lower()
            vendor = (device.get("ID_VENDOR") or "").lower()
            if vendor_id == GOOGLE_VENDOR_ID or "google" in vendor:
                found.append(device)
        return found

    def _refresh_attached(self) -> None:
        devices = self._google_devices()
        attached = bool(devices)
        serials = sorted(
            {
                str(device.get("ID_SERIAL_SHORT"))
                for device in devices
                if device.get("ID_SERIAL_SHORT")
            }
        )
        self.serials = serials
        if attached and not self.attached:
            self.attached = True
            self.attached_at = time.monotonic()
            self.start_failures = 0
            self.last_adb_check = 0.0
            self.missing_since = None
            self.notify_key = ""
            log.info("Pixel attached (serials: %s)", ", ".join(serials) or "unknown")
        elif not attached and self.attached:
            self.attached = False
            log.info("Pixel detached")
            self._on_unplug()

    def _on_unplug(self) -> None:
        self._stop_panel("phone unplugged")
        try:
            paths.disabled_marker().unlink(missing_ok=True)
        except OSError:
            pass
        self.start_failures = 0
        self.missing_since = None
        self.last_state = None
        self.notify_key = ""
        if self.cfg.stop_adb_on_unplug:
            adb.kill_server()

    # -- device state --------------------------------------------------

    def _select_device(self, states: dict[str, str]) -> tuple[str | None, str | None]:
        for serial in self.serials:
            if serial in states:
                return serial, states[serial]
        if len(states) == 1:
            serial, state = next(iter(states.items()))
            return serial, state
        # Prefer an authorized device if udev did not give us a usable serial.
        for serial, state in states.items():
            if state == "device":
                return serial, state
        for serial, state in states.items():
            if state.startswith("no permissions"):
                return serial, state
        return None, None

    def _tick(self) -> None:
        self._poll_panel()
        if not self.attached:
            return
        now = time.monotonic()
        if now - self.last_adb_check < ADB_POLL_INTERVAL:
            return
        self.last_adb_check = now

        try:
            states = adb.devices()
        except adb.AdbError as exc:
            log.warning("adb devices failed: %s", exc)
            self._notify(
                "adb-error",
                "Pixel Panel cannot talk to adb",
                "Check that the app is installed correctly.",
                urgency="critical",
            )
            return

        serial, state = self._select_device(states)
        if state != self.last_state:
            log.info("adb state: %s (%s)", state or "absent", serial or "no serial")
            self.last_state = state

        if state == "device":
            self.missing_since = None
            if paths.disabled_marker().exists():
                return
            if self.panel is not None and self.panel.poll() is None:
                return
            if now - self.last_start < RESTART_DELAY:
                return
            if self.start_failures >= MAX_START_FAILURES:
                self._notify(
                    "start-failed",
                    "Pixel Panel could not start",
                    "Check: journalctl --user -u pixel-panel-watcher -n 80",
                    urgency="critical",
                )
                return
            if serial:
                self._start_panel(serial)
            return

        if state == "unauthorized":
            self._stop_panel("USB debugging is not authorized")
            self._notify(
                "unauthorized",
                "Pixel connected",
                "Unlock the phone and tap Allow on the USB debugging prompt.",
            )
            return

        if state and state.startswith("no permissions"):
            self._stop_panel("no USB permission")
            self._notify(
                "permissions",
                "Pixel USB permission missing",
                "Run the Pixel Panel installer with sudo once to add the udev rule.",
                urgency="critical",
            )
            return

        if state in ("offline", "authorizing", "connecting"):
            self.missing_since = self.missing_since or now
            if now - self.missing_since > 3:
                self._stop_panel("phone is offline")
                self._notify(
                    "offline",
                    "Pixel Panel is waiting for the phone",
                    "Unlock the phone and keep USB debugging enabled.",
                )
            return

        # No adb device at all while a Google USB device is present.
        self.missing_since = self.missing_since or now
        if now - self.missing_since > 8:
            if self.panel is not None:
                self._stop_panel("adb device disappeared")
            if not paths.disabled_marker().exists():
                self._notify(
                    "no-adb",
                    "Pixel connected, but adb is not available",
                    "Enable Developer options → USB debugging, then unplug and replug.",
                )

    # -- panel process -------------------------------------------------

    def _start_panel(self, serial: str) -> None:
        if self.panel is not None and self.panel.poll() is None:
            return
        self.last_start = time.monotonic()
        env = util.process_env([paths.adb_bin().parent if paths.adb_bin() else None])
        env["PYTHONPATH"] = str(paths.APP_ROOT) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        env["PIXEL_PANEL_SERIAL"] = serial
        env["QT_QPA_PLATFORM"] = "xcb"

        command = [sys.executable, "-m", "pixel_panel.panel", "--serial", serial]
        log.info("Starting panel for %s", serial)
        try:
            self.panel = subprocess.Popen(
                command,
                cwd=str(paths.APP_ROOT),
                env=env,
            )
            self.panel_started = time.monotonic()
            self.notify_key = ""
        except OSError as exc:
            log.error("Could not launch the panel: %s", exc)
            self.start_failures += 1
            self._notify(
                "launch-failed",
                "Pixel Panel could not start",
                str(exc),
                urgency="critical",
            )

    def _poll_panel(self) -> None:
        if self.panel is None:
            return
        code = self.panel.poll()
        if code is None:
            return
        runtime = time.monotonic() - self.panel_started
        log.info("Panel exited with code %s after %.1fs", code, runtime)
        self.panel = None
        self.last_start = time.monotonic()
        if runtime > 20:
            self.start_failures = 0
        if code not in (0, None):
            self.start_failures += 1
            if self.start_failures >= MAX_START_FAILURES:
                self._notify(
                    "start-failed",
                    "Pixel Panel keeps stopping",
                    "Check: journalctl --user -u pixel-panel-watcher -n 80",
                    urgency="critical",
                )
            else:
                self._notify(
                    "start-error",
                    "Pixel Panel stopped unexpectedly",
                    "It will try again in a few seconds.",
                )

    def _stop_panel(self, reason: str) -> None:
        if self.panel is None:
            return
        log.info("Stopping panel (%s)", reason)
        panel_control.send("quit", timeout=1.0)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if self.panel.poll() is not None:
                break
            time.sleep(0.1)
        if self.panel.poll() is None:
            try:
                self.panel.terminate()
                self.panel.wait(timeout=2.0)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    self.panel.kill()
                except ProcessLookupError:
                    pass
        self.panel = None

    # -- notifications -------------------------------------------------

    def _notify(self, key: str, title: str, body: str, urgency: str = "normal") -> None:
        now = time.monotonic()
        if key == self.notify_key and now - self.notify_at < 300:
            return
        self.notify_key = key
        self.notify_at = now
        log.info("Notification: %s — %s", title, body)
        util.notify(title, body, key=key, urgency=urgency)

    # -- main loop -----------------------------------------------------

    def _handle_events(self) -> None:
        if self.monitor is None:
            return
        while self.monitor.poll(0) is not None:
            pass
        self._refresh_attached()

    def run(self) -> int:
        self._refresh_attached()
        log.info(
            "Watching for Pixel (config: %s; udev: %s)",
            paths.config_file(),
            "monitor" if self.monitor else "polling",
        )
        while not self.stopping:
            if self.monitor is not None:
                try:
                    event = self.monitor.poll(timeout=1.0 if self.attached else 5.0)
                except Exception as exc:
                    log.warning("udev monitor error: %s", exc)
                    event = None
                if event is not None:
                    self._handle_events()
            else:
                time.sleep(2.0 if not self.attached else 1.0)
                self._refresh_attached()

            if self.attached:
                self._tick()
            else:
                self._poll_panel()
                if self.panel is not None:
                    self._stop_panel("no phone attached")

        self._stop_panel("watcher stopping")
        if self.monitor is not None:
            try:
                self.monitor.close()
            except Exception:
                pass
        return 0

    def stop(self) -> None:
        self.stopping = True


def _acquire_lock():
    lock_path = paths.runtime_dir() / "watcher.lock"
    handle = lock_path.open("w")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixel-panel-watcher", description="Watch for a connected Pixel")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    util.setup_logging(args.verbose)

    lock = _acquire_lock()
    if lock is None:
        log.error("Another Pixel Panel watcher is already running")
        return 0

    watcher = Watcher()

    def handle_signal(signum, frame):
        del frame
        log.info("Signal %s received; stopping", signum)
        watcher.stop()

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(sig, handle_signal)
        except (OSError, ValueError):
            pass

    try:
        return watcher.run()
    finally:
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
