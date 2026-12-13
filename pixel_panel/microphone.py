"""Expose the phone microphone as a selectable PipeWire device."""

from __future__ import annotations

import logging
import os
import re
import signal
import shutil
import subprocess
import time

from . import paths, util

log = logging.getLogger(__name__)

SINK_NAME = "pixel_mic"
SOURCE_NAME = "pixel_mic_source"
PROCESS_MARKER = "PixelPanelMic-"


class Microphone:
    def __init__(self, serial: str) -> None:
        self.serial = serial
        self.process: subprocess.Popen | None = None
        self.loopback: subprocess.Popen | None = None
        self.active = False
        self.description = "Pixel-10-Microphone"

    def _pactl(self, args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["pactl", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _stop_process(self, process: subprocess.Popen | None) -> None:
        if process is None or process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=2.5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except ProcessLookupError:
                pass

    def _unload_legacy_modules(self) -> None:
        """Clean up virtual devices made by the old module-remap-source build."""

        try:
            listing = self._pactl(["list", "short", "modules"], timeout=5.0)
        except (OSError, subprocess.TimeoutExpired):
            return
        for line in listing.stdout.splitlines():
            parts = line.split(maxsplit=2)
            if len(parts) < 3:
                continue
            module_id, module_name, rest = parts
            if (
                module_name == "module-null-sink" and f"sink_name={SINK_NAME}" in rest
            ) or (
                module_name == "module-remap-source"
                and f"source_name={SOURCE_NAME}" in rest
            ):
                try:
                    self._pactl(["unload-module", module_id])
                except (OSError, subprocess.TimeoutExpired):
                    pass

    def cleanup_stale(self) -> None:
        """Remove processes left behind by a crash."""

        self._unload_legacy_modules()
        try:
            result = subprocess.run(
                ["pgrep", "-f", "pw-loopback.*pixel_mic"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            for line in result.stdout.splitlines():
                try:
                    os.kill(int(line.strip()), signal.SIGTERM)
                except (ValueError, ProcessLookupError):
                    pass
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            result = subprocess.run(
                ["pgrep", "-f", f"scrcpy.*{PROCESS_MARKER}"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            for line in result.stdout.splitlines():
                try:
                    os.kill(int(line.strip()), signal.SIGTERM)
                except (ValueError, ProcessLookupError):
                    pass
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _phone_model(self) -> str:
        adb = paths.adb_bin()
        if not adb:
            return "Pixel"
        try:
            result = subprocess.run(
                [str(adb), "-s", self.serial, "shell", "getprop", "ro.product.model"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            model = result.stdout.strip()
            return model or "Pixel"
        except (OSError, subprocess.TimeoutExpired):
            return "Pixel"

    def _has_device(self, name: str) -> bool:
        try:
            sinks = self._pactl(["list", "short", "sinks"], timeout=4.0).stdout
            sources = self._pactl(["list", "short", "sources"], timeout=4.0).stdout
        except (OSError, subprocess.TimeoutExpired):
            return False
        return any(line.split("\t")[1:2] == [name] for line in (sinks + sources).splitlines())

    def _sink_inputs(self) -> dict[int, str]:
        try:
            listing = self._pactl(["list", "sink-inputs"], timeout=5.0)
        except (OSError, subprocess.TimeoutExpired):
            return {}
        blocks: dict[int, str] = {}
        for block in listing.stdout.split("Sink Input #")[1:]:
            header, _, body = block.partition("\n")
            try:
                input_id = int(header.strip())
            except ValueError:
                continue
            blocks[input_id] = body
        return blocks

    def _route_mic_stream(self, before: set[int]) -> bool:
        for _ in range(5):
            inputs = self._sink_inputs()
            candidates = [
                input_id
                for input_id, body in inputs.items()
                if input_id not in before and 'application.name = "scrcpy"' in body
            ]
            if not candidates and self.process is not None:
                pid_marker = f'application.process.id = "{self.process.pid}"'
                candidates = [
                    input_id
                    for input_id, body in inputs.items()
                    if input_id not in before and pid_marker in body
                ]
            if candidates:
                for input_id in candidates:
                    try:
                        move = self._pactl(["move-sink-input", str(input_id), SINK_NAME])
                    except (OSError, subprocess.TimeoutExpired):
                        continue
                    if move.returncode == 0:
                        log.info("Routed microphone stream %s to %s", input_id, SINK_NAME)
                        return True
            time.sleep(0.4)
        return False

    def enable(self) -> tuple[bool, str]:
        if self.active:
            return True, "already active"

        self.cleanup_stale()
        scrcpy = paths.scrcpy_bin()
        adb = paths.adb_bin()
        pw_loopback = shutil.which("pw-loopback")
        if scrcpy is None or adb is None:
            return False, "scrcpy/adb was not found"
        if not pw_loopback or not shutil.which("pactl"):
            return False, "pw-loopback/pactl is not installed (PipeWire is required)"

        model = self._phone_model()
        safe_description = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{model} Microphone").strip("-") or "Pixel-Microphone"
        self.description = safe_description

        capture_props = (
            f"media.class=Audio/Sink node.name={SINK_NAME} "
            "node.description=Pixel-Mic-Sink device.description=Pixel-Mic-Sink "
            "device.class=sound node.virtual=false"
        )
        playback_props = (
            f"media.class=Audio/Source node.name={SOURCE_NAME} "
            f"node.description={safe_description} device.description={safe_description} "
            "device.class=sound node.virtual=false"
        )

        try:
            self.loopback = subprocess.Popen(
                [
                    str(pw_loopback),
                    "-m",
                    "[ FL FR ]",
                    "--capture-props",
                    capture_props,
                    "--playback-props",
                    playback_props,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return False, str(exc)

        for _ in range(10):
            if self.loopback.poll() is not None:
                self.loopback = None
                return False, "pw-loopback exited while creating the virtual mic"
            if self._has_device(SINK_NAME) or self._has_device(SOURCE_NAME):
                break
            time.sleep(0.2)
        else:
            self._stop_process(self.loopback)
            self.loopback = None
            return False, "the virtual microphone did not appear"

        env = util.process_env([scrcpy.parent, adb.parent])
        env["PULSE_SINK"] = SINK_NAME
        env["ADB"] = str(adb)
        command = [
            str(scrcpy),
            "--serial",
            self.serial,
            "--no-video",
            "--audio-source=mic",
            "--audio-codec=opus",
            "--window-title",
            f"{PROCESS_MARKER}{os.getpid()}",
        ]
        before_inputs = set(self._sink_inputs())
        try:
            self.process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except OSError as exc:
            self._stop_process(self.loopback)
            self.loopback = None
            return False, str(exc)

        time.sleep(0.8)
        if self.process.poll() is not None:
            self._stop_process(self.loopback)
            self.loopback = None
            self.process = None
            return False, "the phone microphone capture exited"

        if not self._route_mic_stream(before_inputs):
            self.disable()
            return False, "could not route the phone microphone to the virtual source"

        self.active = True
        log.info("Phone microphone enabled as %r", self.description)
        return True, self.description

    def disable(self) -> None:
        process, self.process = self.process, None
        self._stop_process(process)
        loopback, self.loopback = self.loopback, None
        self._stop_process(loopback)
        self._unload_legacy_modules()
        self.active = False
        log.info("Phone microphone disabled")
