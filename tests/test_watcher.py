from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pixel_panel import config, paths, watcher


class WatcherStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["XDG_RUNTIME_DIR"] = self.tmp.name
        self.w = watcher.Watcher.__new__(watcher.Watcher)
        self.w.cfg = config.Config()
        self.w.panel = None
        self.w.panel_started = 0.0
        self.w.attached = True
        self.w.attached_at = time.monotonic() - 10
        self.w.serials = ["MOCKPIXEL"]
        self.w.last_adb_check = 0.0
        self.w.last_start = 0.0
        self.w.start_failures = 0
        self.w.missing_since = None
        self.w.notify_key = ""
        self.w.notify_at = 0.0
        self.w.stopping = False
        self.w.last_state = None
        self.w._start_panel = Mock()
        self.w._stop_panel = Mock()
        self.notify = Mock()
        self.notify_patch = patch.object(watcher.util, "notify", self.notify)
        self.notify_patch.start()

    def tearDown(self) -> None:
        self.notify_patch.stop()
        self.tmp.cleanup()

    @patch.object(watcher.adb, "devices", return_value={"MOCKPIXEL": "device"})
    def test_authorized_starts_panel(self, _devices) -> None:
        self.w._tick()
        self.w._start_panel.assert_called_once_with("MOCKPIXEL")

    @patch.object(watcher.adb, "devices", return_value={"MOCKPIXEL": "unauthorized"})
    def test_unauthorized_notifies(self, _devices) -> None:
        self.w._tick()
        self.w._start_panel.assert_not_called()
        self.assertIn("unauthorized", self.notify.call_args.kwargs["key"])

    @patch.object(watcher.adb, "devices", return_value={"MOCKPIXEL": "device"})
    def test_stop_marker_blocks_start(self, _devices) -> None:
        paths.disabled_marker().touch()
        self.w._tick()
        self.w._start_panel.assert_not_called()

    @patch.object(watcher.adb, "devices", return_value={})
    def test_no_adb_notifies_after_timeout(self, _devices) -> None:
        self.w.missing_since = time.monotonic() - 30
        self.w._tick()
        self.w._start_panel.assert_not_called()
        self.assertIn("no-adb", self.notify.call_args.kwargs["key"])

    @patch.object(watcher.adb, "devices", return_value={"MOCKPIXEL": "device"})
    def test_disabled_panel_does_not_restart(self, _devices) -> None:
        panel = Mock()
        panel.poll.return_value = None
        self.w.panel = panel
        self.w._tick()
        self.w._start_panel.assert_not_called()

    @patch.object(watcher.adb, "devices", return_value={"OTHER": "device"})
    def test_prefers_udev_serial(self, _devices) -> None:
        self.w.serials = ["MOCKPIXEL"]
        self.w.serials = ["MOCKPIXEL"]
        self.w._tick()
        # With one adb device and no serial match, the single device is used.
        self.w._start_panel.assert_called_once_with("OTHER")


class WatcherLifecycleTests(unittest.TestCase):
    def test_no_permissions_state(self) -> None:
        w = watcher.Watcher.__new__(watcher.Watcher)
        w.serials = ["ABC"]
        self.assertEqual(w._select_device({"ABC": "no permissions (udev)"})[1], "no permissions (udev)")

    def test_selects_matching_serial_among_many(self) -> None:
        w = watcher.Watcher.__new__(watcher.Watcher)
        w.serials = ["PHONE"]
        serial, state = w._select_device({"PHONE": "unauthorized", "EMU": "device"})
        self.assertEqual(serial, "PHONE")
        self.assertEqual(state, "unauthorized")


if __name__ == "__main__":
    unittest.main()
