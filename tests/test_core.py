from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pixel_panel import adb, config
from pixel_panel.metrics import FRAME_SIDE, Rect, compute_layout


class AdbParsingTests(unittest.TestCase):
    def test_devices(self) -> None:
        output = """List of devices attached
        1234567890\tdevice
        R58M1234567\tunauthorized
        emulator-5554\tdevice

        """
        self.assertEqual(
            adb.parse_devices(output),
            {
                "1234567890": "device",
                "R58M1234567": "unauthorized",
                "emulator-5554": "device",
            },
        )

    def test_devices_ignores_daemon_noise(self) -> None:
        output = "* daemon not running; starting now at tcp:5037\nList of devices attached\nABC\tdevice\n"
        self.assertEqual(adb.parse_devices(output), {"ABC": "device"})

    def test_devices_no_permissions_state(self) -> None:
        output = (
            "List of devices attached\n"
            "ABC\tno permissions (user in plugdev group; are your udev rules wrong?)\n"
        )
        self.assertEqual(
            adb.parse_devices(output),
            {"ABC": "no permissions (user in plugdev group; are your udev rules wrong?)"},
        )

    def test_devices_long_output(self) -> None:
        output = "List of devices attached\nABC\tdevice product:panther model:Pixel_10 device:panther\n"
        self.assertEqual(adb.parse_devices(output), {"ABC": "device"})

    def test_wm_size_prefers_override(self) -> None:
        output = "Physical size: 1080x2424\nOverride size: 720x1600\n"
        self.assertEqual(adb.parse_wm_size(output), (720, 1600))

    def test_wm_size_physical(self) -> None:
        self.assertEqual(adb.parse_wm_size("Physical size: 1080x2400\n"), (1080, 2400))

    def test_current_display_size(self) -> None:
        output = "  init=1080x2424 420dpi cur=1080x2424 app=1080x2424 rng=1080x0-2424x0\n"
        self.assertEqual(adb.parse_current_display_size(output), (1080, 2424))

    def test_rotation(self) -> None:
        self.assertEqual(adb.parse_rotation("  SurfaceOrientation: 3\n"), 3)
        self.assertIsNone(adb.parse_rotation("nothing here"))


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = config.Config()
        self.screen = Rect(1440, 838, 2560, 1440)

    def test_portrait_panel(self) -> None:
        layout = compute_layout(self.screen, 1080 / 2424, self.cfg)
        self.assertEqual(layout.panel.width, 420)
        self.assertEqual(layout.panel.height, round(420 / (1080 / 2424)))
        self.assertEqual(layout.frame.right, self.screen.right)
        self.assertEqual(layout.panel.right, self.screen.right - FRAME_SIDE)
        self.assertEqual(layout.frame.x, layout.panel.x - FRAME_SIDE)
        self.assertGreaterEqual(layout.frame.y, self.screen.y)
        self.assertLessEqual(layout.frame.bottom, self.screen.bottom)
        self.assertEqual(layout.tab_open.right, layout.frame.x)
        self.assertEqual(layout.tab_closed.right, self.screen.right)
        self.assertEqual(layout.tab_open.y + layout.tab_open.height // 2, layout.frame.y + layout.frame.height // 2)

    def test_panel_shrinks_on_short_screen(self) -> None:
        screen = Rect(0, 0, 1920, 768)
        layout = compute_layout(screen, 1080 / 2424, self.cfg)
        self.assertLessEqual(layout.frame.height, int(768 * self.cfg.panel_height_fraction))
        self.assertLess(layout.panel.width, 420)
        self.assertLessEqual(layout.frame.bottom, screen.height)

    def test_landscape_uses_width_budget(self) -> None:
        layout = compute_layout(self.screen, 2424 / 1080, self.cfg)
        self.assertLessEqual(layout.panel.width, int(self.screen.width * 0.5) + 1)
        self.assertGreater(layout.panel.width, layout.panel.height)
        self.assertLessEqual(layout.frame.bottom, self.screen.bottom)

    def test_offscreen_coordinates(self) -> None:
        screen = Rect(100, 50, 1200, 900)
        layout = compute_layout(screen, 0.45, self.cfg)
        self.assertEqual(layout.frame.right, 1300)
        self.assertGreaterEqual(layout.frame.y, 50)
        self.assertLessEqual(layout.frame.bottom, 950)

    def test_invalid_aspect_falls_back(self) -> None:
        layout = compute_layout(self.screen, 0, self.cfg)
        self.assertGreater(layout.panel.width, 0)
        self.assertGreater(layout.panel.height, 0)


class ConfigTests(unittest.TestCase):
    def test_load_overrides_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                """
                panel_width = 99999
                audio = true
                tab_width = 2
                scrcpy_args = ["--max-fps=60"]
                mystery = 1
                """,
                encoding="utf-8",
            )
            cfg = config.load(path)
            self.assertEqual(cfg.panel_width, 1200)
            self.assertTrue(cfg.audio)
            self.assertEqual(cfg.tab_width, 24)
            self.assertEqual(cfg.scrcpy_args, ("--max-fps=60",))

    def test_missing_file_uses_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config.load(Path(tmp) / "missing.toml")
            self.assertEqual(cfg.panel_width, 420)
            self.assertTrue(cfg.start_open)


if __name__ == "__main__":
    unittest.main()
