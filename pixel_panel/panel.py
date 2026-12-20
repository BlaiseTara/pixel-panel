"""The on-demand phone panel.

This process is only started while a phone is connected.  It shows a small
edge handle, launches scrcpy, and asks KWin to dock/minimise the rather
un-cooperative XWayland window.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

# Qt must use XWayland here: KWin can position X11 clients, and Xlib lets us
# find the scrcpy window and observe its geometry.
os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMenu, QWidget

from . import adb, config, kwin, microphone, notifications, panel_control, paths, phone_files, util
from .file_browser import PhoneFileDialog
from .metrics import FRAME_BOTTOM, FRAME_SIDE, FRAME_TOP, Layout, Rect, compute_layout
from .x11 import X11, X11Error

log = logging.getLogger(__name__)

REMOTE_IMAGE_DIR = "/sdcard/Pictures/PixelPanel"


def _friendly_path(path: Path) -> str:
    home = Path.home()
    if path == home:
        return "~"
    try:
        return f"~/{path.relative_to(home)}"
    except ValueError:
        return str(path)


class ScreenshotWorker(QThread):
    done = Signal(bool, bytes, str)

    def __init__(self, adb_bin: Path, serial: str) -> None:
        super().__init__()
        self.adb_bin = adb_bin
        self.serial = serial

    def run(self) -> None:
        try:
            result = subprocess.run(
                [str(self.adb_bin), "-s", self.serial, "exec-out", "screencap", "-p"],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if result.returncode == 0 and result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
                self.done.emit(True, result.stdout, "")
                return
            error = (result.stderr or b"").decode("utf-8", "replace").strip()
            self.done.emit(False, b"", error or "screencap failed")
        except Exception as exc:
            self.done.emit(False, b"", str(exc))


class PushImagesWorker(QThread):
    done = Signal(int, str)

    def __init__(
        self,
        adb_bin: Path,
        serial: str,
        files: list[Path],
        cleanup: list[Path] | None = None,
    ) -> None:
        super().__init__()
        self.adb_bin = adb_bin
        self.serial = serial
        self.files = files
        self.cleanup = cleanup or []

    def run(self) -> None:
        sent = 0
        errors: list[str] = []
        try:
            subprocess.run(
                [
                    str(self.adb_bin),
                    "-s",
                    self.serial,
                    "shell",
                    "mkdir",
                    "-p",
                    REMOTE_IMAGE_DIR,
                ],
                capture_output=True,
                timeout=10,
                check=False,
            )
            for index, local in enumerate(self.files):
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", local.name)
                remote = f"{REMOTE_IMAGE_DIR}/pixel-panel-{int(time.time())}-{index}-{safe_name}"
                try:
                    result = subprocess.run(
                        [str(self.adb_bin), "-s", self.serial, "push", str(local), remote],
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    if result.returncode != 0:
                        error = (result.stderr or b"").decode("utf-8", "replace").strip()
                        errors.append(f"{local.name}: {error or 'push failed'}")
                        continue
                    sent += 1
                    subprocess.run(
                        [
                            str(self.adb_bin),
                            "-s",
                            self.serial,
                            "shell",
                            "am",
                            "broadcast",
                            "-a",
                            "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
                            "-d",
                            f"file://{remote}",
                        ],
                        capture_output=True,
                        timeout=10,
                        check=False,
                    )
                except Exception as exc:
                    errors.append(f"{local.name}: {exc}")
        finally:
            for path in self.cleanup:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        self.done.emit(sent, "\n".join(errors))


class PushFilesWorker(QThread):
    """Send arbitrary local files to the phone's Download/PixelPanel folder."""

    done = Signal(int, str)

    def __init__(self, serial: str, files: list[Path]) -> None:
        super().__init__()
        self.serial = serial
        self.files = files

    def run(self) -> None:
        try:
            sent, errors = phone_files.push_files(self.serial, self.files)
        except Exception as exc:
            sent, errors = 0, str(exc)
        self.done.emit(sent, errors)


class PullFilesWorker(QThread):
    """Copy selected phone files into a local folder."""

    done = Signal(int, str, str)

    def __init__(self, serial: str, remote_paths: list[str], destination: Path) -> None:
        super().__init__()
        self.serial = serial
        self.remote_paths = remote_paths
        self.destination = destination

    def run(self) -> None:
        try:
            saved, errors = phone_files.pull_files(
                self.serial, self.remote_paths, self.destination
            )
            self.done.emit(len(saved), str(self.destination), errors)
        except Exception as exc:
            self.done.emit(0, str(self.destination), str(exc))


class TabWindow(QWidget):
    toggled = Signal()
    stop_requested = Signal()
    settings_requested = Signal()
    fit_requested = Signal()
    power_requested = Signal()
    volume_up_requested = Signal()
    volume_down_requested = Signal()
    wake_requested = Signal()
    rotate_requested = Signal()
    clipboard_requested = Signal()
    screenshot_requested = Signal()
    image_requested = Signal()
    send_files_requested = Signal()
    browse_files_requested = Signal()
    microphone_requested = Signal()

    _BUTTONS = (
        ("power", 62, 88),
        ("volume_up", 90, 116),
        ("volume_down", 118, 144),
        ("rotate", 146, 172),
        ("clipboard", 174, 200),
        ("screenshot", 202, 228),
    )

    def __init__(self, cfg: config.Config, caption: str) -> None:
        super().__init__(None)
        self._open = False
        self._hover = False
        self._hover_button: str | None = None
        self._pressed_button: str | None = None
        self._battery_level: int | None = None
        self._battery_charging = False
        self._microphone_active = False
        self._caption = caption
        self._accent = self.palette().highlight().color()
        self._text = self.palette().windowText().color()

        self.setWindowTitle(caption)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setFixedSize(cfg.tab_width, cfg.tab_height)
        self.setCursor(Qt.PointingHandCursor)
        self._update_tooltip()

    def set_open(self, is_open: bool) -> None:
        self._open = is_open
        self._update_tooltip()
        self.update()

    def set_battery(self, level: int | None, charging: bool) -> None:
        self._battery_level = level
        self._battery_charging = charging
        self._update_tooltip()
        self.update()

    def set_microphone(self, active: bool) -> None:
        self._microphone_active = active
        self.update()

    def _update_tooltip(self) -> None:
        if self._hover_button == "power":
            self.setToolTip("Power / wake the phone")
        elif self._hover_button == "volume_up":
            self.setToolTip("Phone volume up")
        elif self._hover_button == "volume_down":
            self.setToolTip("Phone volume down")
        elif self._hover_button == "rotate":
            self.setToolTip("Rotate the mirrored display 90°")
        elif self._hover_button == "clipboard":
            self.setToolTip("Send the PC clipboard to the phone and paste")
        elif self._hover_button == "screenshot":
            self.setToolTip("Copy a phone screenshot to the PC clipboard")
        else:
            state = "click to hide the phone panel" if self._open else "click to show the phone panel"
            battery = ""
            if self._battery_level is not None:
                battery = f" — battery {self._battery_level}%"
                if self._battery_charging:
                    battery += " (charging)"
            self.setToolTip(f"Pixel Panel — {state}{battery}")

    def _button_at(self, position) -> str:
        width = self.width()
        for name, top, bottom in self._BUTTONS:
            if QRectF(7, top, width - 14, bottom - top).contains(position):
                return name
        return "toggle"

    def _flash(self, button: str) -> None:
        self._pressed_button = button
        self.update()
        QTimer.singleShot(140, self._clear_pressed)

    def _clear_pressed(self) -> None:
        self._pressed_button = None
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._hover_button = None
        self._update_tooltip()
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        button = self._button_at(event.position())
        if button != self._hover_button:
            self._hover_button = button
            self._update_tooltip()
            self.update()
        super().mouseMoveEvent(event)

    def _draw_power(self, painter: QPainter, cx: float, cy: float, color: QColor) -> None:
        pen = QPen(color, 1.6)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        radius = 5.5
        painter.drawArc(QRectF(cx - radius, cy - radius, radius * 2, radius * 2), 135 * 16, 270 * 16)
        painter.drawLine(QPointF(cx, cy - radius - 1), QPointF(cx, cy - 1))

    def _draw_volume(self, painter: QPainter, cx: float, cy: float, color: QColor, plus: bool) -> None:
        pen = QPen(color, 1.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        speaker = QPainterPath()
        speaker.moveTo(cx - 8, cy - 3)
        speaker.lineTo(cx - 5, cy - 3)
        speaker.lineTo(cx - 1, cy - 7)
        speaker.lineTo(cx - 1, cy + 7)
        speaker.lineTo(cx - 5, cy + 3)
        speaker.lineTo(cx - 8, cy + 3)
        speaker.closeSubpath()
        painter.drawPath(speaker)
        painter.drawLine(QPointF(cx + 4, cy), QPointF(cx + 10, cy))
        if plus:
            painter.drawLine(QPointF(cx + 7, cy - 3), QPointF(cx + 7, cy + 3))

    def _draw_rotate(self, painter: QPainter, cx: float, cy: float, color: QColor) -> None:
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        rect = QRectF(cx - 6.5, cy - 6.5, 13, 13)
        painter.drawArc(rect, 40 * 16, 300 * 16)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        arrow = QPainterPath()
        arrow.moveTo(cx + 7.5, cy - 7.0)
        arrow.lineTo(cx + 3.0, cy - 6.8)
        arrow.lineTo(cx + 6.6, cy - 2.8)
        arrow.closeSubpath()
        painter.drawPath(arrow)

    def _draw_clipboard(self, painter: QPainter, cx: float, cy: float, color: QColor) -> None:
        pen = QPen(color, 1.35)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(cx - 7, cy - 6.5, 10, 13), 2.0, 2.0)
        painter.drawRoundedRect(QRectF(cx - 3, cy - 3.5, 10, 13), 2.0, 2.0)
        painter.drawLine(QPointF(cx - 5.0, cy - 6.5), QPointF(cx - 2.0, cy - 6.5))

    def _draw_screenshot(self, painter: QPainter, cx: float, cy: float, color: QColor) -> None:
        pen = QPen(color, 1.35)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(cx - 8, cy - 5, 16, 11), 2.0, 2.0)
        painter.drawRoundedRect(QRectF(cx - 2.5, cy - 7.5, 5, 3), 1.2, 1.2)
        painter.drawEllipse(QPointF(cx, cy + 0.5), 3.3, 3.3)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(cx + 5, cy - 2), 0.9, 0.9)

    def _draw_battery(self, painter: QPainter, cx: float, top: float, color: QColor) -> None:
        body = QRectF(cx - 9, top - 4.5, 18, 9)
        pen = QPen(color, 1.2)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(body, 2.0, 2.0)
        painter.drawLine(QPointF(body.right() + 1, top - 1.8), QPointF(body.right() + 1, top + 1.8))
        if self._battery_level is None:
            return
        if self._battery_charging:
            fill = QColor("#5ec8ff")
        elif self._battery_level <= 15:
            fill = QColor("#ff6b6b")
        elif self._battery_level <= 35:
            fill = QColor("#f0b35a")
        else:
            fill = QColor("#35d07f")
        fill.setAlpha(235)
        inner = body.adjusted(2, 2, -2, -2)
        inner.setWidth(inner.width() * max(0, min(100, self._battery_level)) / 100.0)
        if inner.width() > 0:
            painter.fillRect(inner, fill)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        outer = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(outer, 11, 11)

        base = self.palette().window().color()
        base.setAlpha(242)
        gradient = QLinearGradient(outer.left(), 0, outer.right(), 0)
        gradient.setColorAt(0.0, base.lighter(108))
        gradient.setColorAt(1.0, base.darker(108))
        painter.fillPath(path, QBrush(gradient))

        if self._hover:
            overlay = QColor(255, 255, 255, 18) if self._text.lightness() > 128 else QColor(0, 0, 0, 20)
            painter.fillPath(path, QBrush(overlay))

        border = QColor(self._accent)
        border.setAlpha(190)
        painter.setPen(QPen(border, 1.3))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        # Battery / connection indicator.
        battery_color = QColor(self._text)
        battery_color.setAlpha(175)
        self._draw_battery(painter, outer.center().x(), outer.top() + 13, battery_color)

        # Little phone glyph.
        icon = QColor(self._text)
        icon.setAlpha(225)
        pen = QPen(icon, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        phone = QRectF(outer.center().x() - 6.0, outer.top() + 28, 12.0, 21.0)
        painter.drawRoundedRect(phone, 3.0, 3.0)
        painter.drawLine(
            QPointF(outer.center().x() - 2.5, phone.top() + 4),
            QPointF(outer.center().x() + 2.5, phone.top() + 4),
        )
        painter.setBrush(icon)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(outer.center().x(), phone.bottom() - 3.5), 1.2, 1.2)

        # Separator between the handle and the side buttons.
        divider = QColor(self._accent)
        divider.setAlpha(80)
        painter.setPen(QPen(divider, 1))
        painter.drawLine(QPointF(outer.left() + 7, outer.top() + 58), QPointF(outer.right() - 7, outer.top() + 58))

        # Handle buttons.
        for name, top, bottom in self._BUTTONS:
            rect = QRectF(7, top, self.width() - 14, bottom - top)
            if name == self._hover_button or name == self._pressed_button:
                highlight = QColor(self._accent)
                highlight.setAlpha(90 if name == self._pressed_button else 45)
                painter.setPen(Qt.NoPen)
                painter.setBrush(highlight)
                painter.drawRoundedRect(rect, 7, 7)

            button_color = QColor(self._accent if name == self._hover_button else self._text)
            button_color.setAlpha(245 if name == self._hover_button else 220)
            cx = outer.center().x()
            cy = (top + bottom) / 2
            if name == "power":
                self._draw_power(painter, cx, cy, button_color)
            elif name == "volume_up":
                self._draw_volume(painter, cx, cy, button_color, plus=True)
            elif name == "volume_down":
                self._draw_volume(painter, cx, cy, button_color, plus=False)
            elif name == "rotate":
                self._draw_rotate(painter, cx, cy, button_color)
            elif name == "clipboard":
                self._draw_clipboard(painter, cx, cy, button_color)
            else:
                self._draw_screenshot(painter, cx, cy, button_color)

        # Chevron: points left when the panel is hidden and right when open.
        cx = outer.center().x()
        cy = outer.bottom() - 28
        size = 4.5
        painter.setPen(QPen(icon, 1.5))
        painter.setBrush(Qt.NoBrush)
        chevron = QPainterPath()
        if self._open:
            chevron.moveTo(cx - size, cy - size)
            chevron.lineTo(cx + size, cy)
            chevron.lineTo(cx - size, cy + size)
        else:
            chevron.moveTo(cx + size, cy - size)
            chevron.lineTo(cx - size, cy)
            chevron.lineTo(cx + size, cy + size)
        painter.drawPath(chevron)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            button = self._button_at(event.position())
            self._flash(button)
            if button == "power":
                self.power_requested.emit()
            elif button == "volume_up":
                self.volume_up_requested.emit()
            elif button == "volume_down":
                self.volume_down_requested.emit()
            elif button == "rotate":
                self.rotate_requested.emit()
            elif button == "clipboard":
                self.clipboard_requested.emit()
            elif button == "screenshot":
                self.screenshot_requested.emit()
            else:
                self.toggled.emit()
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        toggle = QAction("Hide phone panel" if self._open else "Show phone panel", menu)
        toggle.triggered.connect(self.toggled.emit)
        menu.addAction(toggle)

        wake = QAction("Wake phone screen", menu)
        wake.triggered.connect(self.wake_requested.emit)
        menu.addAction(wake)

        rotate = QAction("Rotate mirrored display", menu)
        rotate.triggered.connect(self.rotate_requested.emit)
        menu.addAction(rotate)

        clipboard = QAction("Send PC clipboard to phone", menu)
        clipboard.triggered.connect(self.clipboard_requested.emit)
        menu.addAction(clipboard)

        screenshot = QAction("Copy phone screenshot to PC", menu)
        screenshot.triggered.connect(self.screenshot_requested.emit)
        menu.addAction(screenshot)

        image = QAction("Send image file to phone…", menu)
        image.triggered.connect(self.image_requested.emit)
        menu.addAction(image)

        send_files = QAction("Send file(s) to phone…", menu)
        send_files.triggered.connect(self.send_files_requested.emit)
        menu.addAction(send_files)

        browse_files = QAction("Browse && download phone files…", menu)
        browse_files.triggered.connect(self.browse_files_requested.emit)
        menu.addAction(browse_files)

        mic = QAction(
            "Turn phone microphone off" if self._microphone_active else "Turn phone microphone on",
            menu,
        )
        mic.triggered.connect(self.microphone_requested.emit)
        menu.addAction(mic)

        settings = QAction("Settings…", menu)
        settings.triggered.connect(self.settings_requested.emit)
        menu.addAction(settings)

        fit = QAction("Fit to phone screen", menu)
        fit.triggered.connect(self.fit_requested.emit)
        menu.addAction(fit)

        menu.addSeparator()
        stop = QAction("Stop until unplugged", menu)
        stop.triggered.connect(self.stop_requested.emit)
        menu.addAction(stop)

        menu.exec(event.globalPos())


class PhoneFrame(QWidget):
    """Decorative phone body drawn above the mirror with a transparent screen hole."""

    def __init__(self, caption: str) -> None:
        super().__init__(None)
        self._caption = caption
        self._accent = self.palette().highlight().color()
        self.setWindowTitle(caption)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        if self.width() < 2 * FRAME_SIDE + 20 or self.height() < FRAME_TOP + FRAME_BOTTOM + 20:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        outer = QRectF(self.rect())
        body = QPainterPath()
        body.addRoundedRect(outer, 34, 34)
        hole = QRectF(
            FRAME_SIDE,
            FRAME_TOP,
            self.width() - 2 * FRAME_SIDE,
            self.height() - FRAME_TOP - FRAME_BOTTOM,
        )
        screen = QPainterPath()
        screen.addRoundedRect(hole, 20, 20)
        bezel = body.subtracted(screen)

        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, QColor("#1b1e27"))
        gradient.setColorAt(0.35, QColor("#101218"))
        gradient.setColorAt(1.0, QColor("#050608"))
        painter.fillPath(bezel, QBrush(gradient))

        border = QColor(self._accent)
        border.setAlpha(120)
        painter.setPen(QPen(border, 1.4))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(body)
        inner_border = QColor("#434957")
        painter.setPen(QPen(inner_border, 1.1))
        painter.drawRoundedRect(hole, 20, 20)

        # Camera punch-hole and a small bottom speaker grille.
        camera = QPointF(self.width() / 2, FRAME_TOP / 2)
        painter.setPen(QPen(QColor("#353a47"), 1.0))
        painter.setBrush(QColor("#020306"))
        painter.drawEllipse(camera, 5.6, 5.6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#1d3d63"))
        painter.drawEllipse(camera, 2.1, 2.1)
        painter.setBrush(QColor("#6e9bc9"))
        painter.drawEllipse(QPointF(camera.x() - 1.2, camera.y() - 1.2), 0.7, 0.7)

        for dx in range(-12, 13, 5):
            painter.drawEllipse(QPointF(self.width() / 2 + dx, self.height() - 13), 1.2, 1.2)

        # Decorative side buttons on the right rail.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#2b2f3a"))
        painter.drawRoundedRect(QRectF(self.width() - 4, self.height() * 0.24, 3, 62), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(self.width() - 4, self.height() * 0.40, 3, 42), 1.5, 1.5)
        painter.end()


class Panel:
    def __init__(self, app: QApplication, serial: str) -> None:
        self.app = app
        self.serial = serial
        self.cfg = config.load()
        self._quitting = False
        self._exit_code = 0
        self._signal = False
        self._last_apply = 0.0
        self._animating = False
        self._manual_rotate_pending = False
        self._scrcpy_lines: list[str] = []
        self._aspect = 1.0
        self._screen = self._pick_screen()

        self.tab_caption = f"PixelPanelTab-{os.getpid()}"
        self.scrcpy_caption = f"PixelPanel-{os.getpid()}"
        self.frame_caption = f"PixelPanelFrame-{os.getpid()}"

        self._save_screen_rect()
        self.phone_size = self._read_phone_size()
        self._aspect = self.phone_size[0] / self.phone_size[1]
        self.layout: Layout = compute_layout(self.screen_rect, self._aspect, self.cfg)
        self.visible = bool(self.cfg.start_open)

        self.scrcpy: subprocess.Popen[str] | None = None
        self.scrcpy_window = None
        self._find_deadline = time.monotonic() + 25.0

        try:
            self.x11: X11 | None = X11()
        except X11Error as exc:
            log.warning("%s; window observation disabled", exc)
            self.x11 = None

        self.kwin = kwin.KWin()
        if not self.kwin.available():
            log.warning("KWin scripting is unavailable; the panel will not be docked")

        self._screenshot_worker: ScreenshotWorker | None = None
        self._push_worker: PushImagesWorker | None = None
        self._send_worker: PushFilesWorker | None = None
        self._pull_worker: PullFilesWorker | None = None
        self._notifications_seen: dict[str, tuple[str, str, str]] = {}
        self._notifications_initialized = False
        self.microphone = microphone.Microphone(self.serial)
        self.microphone.cleanup_stale()

        self.frame = PhoneFrame(self.frame_caption)
        self.tab = TabWindow(self.cfg, self.tab_caption)
        self.tab.toggled.connect(self.toggle)
        self.tab.stop_requested.connect(self.stop_until_unplugged)
        self.tab.settings_requested.connect(self.open_settings)
        self.tab.fit_requested.connect(self.fit_to_phone)
        self.tab.power_requested.connect(lambda: self._send_key(26, "power"))
        self.tab.volume_up_requested.connect(lambda: self._send_key(24, "volume up"))
        self.tab.volume_down_requested.connect(lambda: self._send_key(25, "volume down"))
        self.tab.wake_requested.connect(lambda: self._send_key(224, "wake screen"))
        self.tab.rotate_requested.connect(self.rotate_display)
        self.tab.clipboard_requested.connect(self.send_clipboard)
        self.tab.screenshot_requested.connect(self.send_screenshot)
        self.tab.image_requested.connect(self.send_image_files)
        self.tab.send_files_requested.connect(self.send_files)
        self.tab.browse_files_requested.connect(self.browse_phone_files)
        self.tab.microphone_requested.connect(self.toggle_microphone)
        self.tab.set_open(self.visible)

        self._install_hook()
        self.tab.show()
        self._apply_state(activate=False)
        self._start_scrcpy()
        self._start_server()

        self.find_timer = QTimer()
        self.find_timer.setInterval(150)
        self.find_timer.timeout.connect(self._find_window)
        self.find_timer.start()

        self.process_timer = QTimer()
        self.process_timer.setInterval(500)
        self.process_timer.timeout.connect(self._poll_scrcpy)
        self.process_timer.start()

        self.watch_timer = QTimer()
        self.watch_timer.setInterval(1000)
        self.watch_timer.timeout.connect(self._watch)
        self.watch_timer.start()

        self.signal_timer = QTimer()
        self.signal_timer.setInterval(200)
        self.signal_timer.timeout.connect(self._check_signal)
        self.signal_timer.start()

        self.battery_timer = QTimer()
        self.battery_timer.setInterval(30_000)
        self.battery_timer.timeout.connect(self._poll_battery)
        self.battery_timer.start()
        QTimer.singleShot(1000, self._poll_battery)

        self.notification_timer = QTimer()
        self.notification_timer.setInterval(6000)
        self.notification_timer.timeout.connect(self._poll_notifications)
        self.notification_timer.start()
        QTimer.singleShot(2500, self._poll_notifications)

        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            try:
                signal.signal(sig, self._on_signal)
            except (OSError, ValueError):
                pass

        self.app.aboutToQuit.connect(self._cleanup)
        log.info(
            "Panel ready: serial=%s phone=%sx%s screen=%s panel=%sx%s at %s,%s",
            self.serial,
            self.phone_size[0],
            self.phone_size[1],
            self.layout.screen,
            self.layout.panel.width,
            self.layout.panel.height,
            self.layout.panel.x,
            self.layout.panel.y,
        )

    # -- setup ---------------------------------------------------------

    def _pick_screen(self):
        for screen in self.app.screens():
            if self.cfg.screen not in ("", "primary") and screen.name() == self.cfg.screen:
                return screen
        if self.cfg.screen not in ("", "primary"):
            log.warning("Screen %r not found; using the primary screen", self.cfg.screen)
        return self.app.primaryScreen() or self.app.screens()[0]

    def _save_screen_rect(self) -> None:
        geometry = self._screen.geometry()
        self.screen_rect = Rect(geometry.x(), geometry.y(), geometry.width(), geometry.height())

    def _read_phone_size(self) -> tuple[int, int]:
        fake = os.environ.get("PIXEL_PANEL_MOCK_SCREEN")
        if fake:
            try:
                width, height = fake.lower().split("x", 1)
                return int(width), int(height)
            except ValueError:
                log.warning("Bad PIXEL_PANEL_MOCK_SCREEN=%r", fake)
        try:
            return adb.display_size(self.serial)
        except (adb.AdbError, ValueError) as exc:
            log.warning("Could not query phone size (%s); using 1080x2424", exc)
            return 1080, 2424

    def _install_hook(self) -> None:
        if not self.kwin.available():
            return
        tab_rect = self.layout.tab_open if self.visible else self.layout.tab_closed
        try:
            self.kwin.install_hook(
                self.scrcpy_caption,
                self.frame_caption,
                self.tab_caption,
                self.layout.panel,
                self.layout.frame,
                tab_rect,
                self.visible,
                self.cfg.all_desktops,
            )
        except kwin.KWinError as exc:
            log.warning("Could not install KWin hook: %s", exc)

    def _start_scrcpy(self) -> None:
        binary = paths.scrcpy_bin()
        if binary is None:
            log.error("scrcpy was not found")
            util.notify("Pixel Panel", "scrcpy was not found. Run the installer again.")
            QTimer.singleShot(0, lambda: self.quit(2))
            return

        panel = self.layout.panel
        command = [
            str(binary),
            "--serial",
            self.serial,
            "--window-title",
            self.scrcpy_caption,
            "--window-borderless",
            "--always-on-top",
            "--window-width",
            str(panel.width),
            "--window-height",
            str(panel.height),
            "--window-x",
            str(panel.x),
            "--window-y",
            str(panel.y),
        ]
        if not self.cfg.audio:
            command.append("--no-audio")
        if self.cfg.lock_orientation:
            command.append("--capture-orientation=@")
        if self.cfg.stay_awake:
            command.append("--stay-awake")
        if self.cfg.turn_screen_off:
            command.append("--turn-screen-off")
        command += list(self.cfg.scrcpy_args)

        env = util.process_env([binary.parent, (paths.adb_bin() or binary).parent])
        env["SDL_VIDEO_DRIVER"] = "x11"
        env["SDL_VIDEODRIVER"] = "x11"
        adb_binary = paths.adb_bin()
        if adb_binary:
            env["ADB"] = str(adb_binary)

        log.info("Launching: %s", " ".join(command))
        try:
            self.scrcpy = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            log.error("Could not start scrcpy: %s", exc)
            util.notify("Pixel Panel", f"Could not start the phone mirror: {exc}")
            QTimer.singleShot(0, lambda: self.quit(2))
            return

        threading.Thread(target=self._read_scrcpy_output, daemon=True).start()

    def _read_scrcpy_output(self) -> None:
        process = self.scrcpy
        if not process or not process.stdout:
            return
        try:
            for line in process.stdout:
                line = line.rstrip()
                if not line:
                    continue
                self._scrcpy_lines.append(line)
                del self._scrcpy_lines[:-80]
                log.info("scrcpy: %s", line)
        except (OSError, ValueError):
            pass

    def _start_server(self) -> None:
        path = str(paths.socket_path())
        QLocalServer.removeServer(path)
        self.server = QLocalServer(self.app)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        if not self.server.listen(path):
            log.error("Could not listen on %s: %s", path, self.server.errorString())
        else:
            self.server.newConnection.connect(self._on_connection)

    # -- docking -------------------------------------------------------

    def _tab_rect(self) -> Rect:
        return self.layout.tab_open if self.visible else self.layout.tab_closed

    def _hidden_frame_rect(self) -> Rect:
        return Rect(
            self.screen_rect.right + 8,
            self.layout.frame.y,
            self.layout.frame.width,
            self.layout.frame.height,
        )

    def _hidden_panel_rect(self) -> Rect:
        frame = self._hidden_frame_rect()
        return Rect(
            frame.x + FRAME_SIDE,
            frame.y + FRAME_TOP,
            self.layout.panel.width,
            self.layout.panel.height,
        )

    def _apply_windows(
        self,
        frame_rect: Rect,
        panel_rect: Rect,
        tab_rect: Rect,
        visible: bool,
        activate: bool,
    ) -> None:
        self._last_apply = time.monotonic()
        try:
            name = self.kwin.apply(
                self.scrcpy_caption,
                self.frame_caption,
                self.tab_caption,
                panel_rect,
                frame_rect,
                tab_rect,
                visible,
                activate=activate,
                all_desktops=self.cfg.all_desktops,
            )
        except kwin.KWinError as exc:
            log.warning("Could not position windows: %s", exc)
            return
        QTimer.singleShot(900, lambda name=name: self.kwin.unload(name))

    def _apply_state(self, activate: bool) -> None:
        self.tab.set_open(self.visible)
        if self.visible:
            frame_rect = self.layout.frame
            panel_rect = self.layout.panel
        else:
            frame_rect = self._hidden_frame_rect()
            panel_rect = self._hidden_panel_rect()
        tab_rect = self.layout.tab_open if self.visible else self.layout.tab_closed
        self._apply_windows(frame_rect, panel_rect, tab_rect, self.visible, activate)

    def _find_window(self) -> None:
        if self._quitting or self.scrcpy is None or self.scrcpy_window is not None:
            return
        if self.x11 is None:
            self.find_timer.stop()
            QTimer.singleShot(1200, lambda: self._apply_state(activate=False))
            return
        window = self.x11.find_window(self.scrcpy_caption)
        if window is None:
            if time.monotonic() > self._find_deadline:
                log.warning("Phone mirror window has not appeared yet")
                self._find_deadline = time.monotonic() + 30.0
            return
        self.scrcpy_window = window
        self.find_timer.stop()
        try:
            geometry = self.x11.geometry(window)
            log.info("Found phone window: %sx%s at %s,%s", geometry.width, geometry.height, geometry.x, geometry.y)
        except Exception as exc:
            log.debug("Could not read phone window geometry: %s", exc)
        if not self.frame.isVisible():
            self.frame.show()
        self._apply_state(activate=False)

    def _toggle_visible(self, visible: bool, activate: bool) -> None:
        if self._quitting or self._animating:
            return
        if visible == self.visible:
            if visible:
                self._apply_state(activate=activate)
            return
        self._slide_to(visible, activate)

    def _slide_to(self, show: bool, activate: bool) -> None:
        """Slide the mirror off the right edge, or pull it back in."""

        if self._animating:
            return

        if self.scrcpy_window is None or self.x11 is None:
            self.visible = show
            self.tab.set_open(show)
            self._apply_state(activate=activate if show else False)
            return

        self._animating = True
        self.visible = show
        self.tab.set_open(show)
        if show and not self.frame.isVisible():
            self.frame.show()

        open_frame = self.layout.frame
        hidden_frame = self._hidden_frame_rect()
        open_panel = self.layout.panel
        hidden_panel = self._hidden_panel_rect()
        if show:
            start_frame, end_frame = hidden_frame, open_frame
            start_panel, end_panel = hidden_panel, open_panel
            start_tab, end_tab = self.layout.tab_closed, self.layout.tab_open
            # Un-minimise while the windows are still fully off-screen.
            self._apply_windows(hidden_frame, hidden_panel, start_tab, True, False)
        else:
            start_frame, end_frame = open_frame, hidden_frame
            start_panel, end_panel = open_panel, hidden_panel
            start_tab, end_tab = self.layout.tab_open, self.layout.tab_closed

        steps = 12

        def frame(index: int = 0) -> None:
            if self._quitting:
                self._animating = False
                return
            progress = min(1.0, index / steps)
            eased = progress * progress * (3.0 - 2.0 * progress)
            frame_x = round(start_frame.x + (end_frame.x - start_frame.x) * eased)
            panel_x = round(start_panel.x + (end_panel.x - start_panel.x) * eased)
            tab_x = round(start_tab.x + (end_tab.x - start_tab.x) * eased)

            if index >= steps:
                self._animating = False
                self._apply_state(activate=activate if show else False)
                return

            self._apply_windows(
                Rect(frame_x, open_frame.y, open_frame.width, open_frame.height),
                Rect(panel_x, open_panel.y, open_panel.width, open_panel.height),
                Rect(tab_x, start_tab.y, start_tab.width, start_tab.height),
                True,
                False,
            )
            QTimer.singleShot(16, lambda: frame(index + 1))

        # Give KWin a moment to un-minimise off-screen before moving it.
        QTimer.singleShot(35 if show else 0, frame)

    def toggle(self) -> None:
        self._toggle_visible(not self.visible, activate=True)
        log.info("Panel %s", "shown" if self.visible else "hidden")

    def _watch(self) -> None:
        if self._quitting or self._animating:
            return

        screen_geometry = self._screen.geometry()
        new_screen = Rect(
            screen_geometry.x(),
            screen_geometry.y(),
            screen_geometry.width(),
            screen_geometry.height(),
        )
        if new_screen != self.screen_rect:
            log.info("Screen geometry changed")
            self.screen_rect = new_screen
            self.layout = compute_layout(self.screen_rect, self._aspect, self.cfg)
            self._install_hook()
            self._apply_state(activate=False)

        if not self.visible:
            return

        if self.scrcpy is None or self.scrcpy_window is None or self.x11 is None:
            return
        if not self.x11.exists(self.scrcpy_window):
            self.scrcpy_window = None
            self._find_deadline = time.monotonic() + 20.0
            if not self.find_timer.isActive():
                self.find_timer.start()
            return

        try:
            current = self.x11.geometry(self.scrcpy_window)
        except Exception:
            return
        target = self.layout.panel
        if time.monotonic() - self._last_apply < 1.5:
            return

        differs = (
            abs(current.x - target.x) > 6
            or abs(current.y - target.y) > 6
            or abs(current.width - target.width) > 6
            or abs(current.height - target.height) > 6
        )
        if not differs:
            return

        # With capture orientation locked, an app/device rotation must not
        # resize the panel.  Only adopt a new aspect after our rotate button.
        current_aspect = current.width / current.height if current.height else self._aspect
        if abs(current_aspect - self._aspect) > 0.04:
            if self.cfg.lock_orientation and not self._manual_rotate_pending:
                log.info("Ignoring external orientation change; keeping the panel fixed")
                self._apply_state(activate=False)
            else:
                self._adopt_aspect(current_aspect)
        elif self.visible:
            log.debug("Re-docking phone window at %sx%s", target.width, target.height)
            self._apply_state(activate=False)

    def _adopt_aspect(self, aspect: float) -> None:
        if abs(aspect - self._aspect) <= 0.03:
            return
        self._aspect = aspect
        self.layout = compute_layout(self.screen_rect, self._aspect, self.cfg)
        self._install_hook()
        self._apply_state(activate=False)

    def _poll_scrcpy(self) -> None:
        if self._quitting or self.scrcpy is None:
            return
        code = self.scrcpy.poll()
        if code is None:
            return
        log.info("scrcpy exited with code %s", code)
        if self._scrcpy_lines:
            log.warning("Last scrcpy output: %s", " | ".join(self._scrcpy_lines[-5:]))
        self.scrcpy = None
        self.quit(0 if code == 0 else 2)

    # -- commands ------------------------------------------------------

    def _on_connection(self) -> None:
        connection = self.server.nextPendingConnection()
        if connection is None:
            return
        try:
            if not connection.waitForReadyRead(300):
                return
            command = bytes(connection.readAll()).decode("utf-8", "replace").strip()
            reply = self._handle_command(command)
            connection.write((reply + "\n").encode())
            connection.flush()
            connection.waitForBytesWritten(300)
        finally:
            connection.disconnectFromServer()
            connection.deleteLater()

    def _handle_command(self, command: str) -> str:
        parts = command.split(maxsplit=1)
        name = parts[0].lower()
        argument = parts[1] if len(parts) > 1 else ""

        if name == "toggle":
            self.toggle()
            return f"ok visible={int(self.visible)}"
        if name == "show":
            self._toggle_visible(True, activate=False)
            return "ok visible=1"
        if name == "hide":
            self._toggle_visible(False, activate=False)
            return "ok visible=0"
        if name == "status":
            return f"ok visible={int(self.visible)} serial={self.serial}"
        if name == "stop":
            self.stop_until_unplugged()
            return "ok stopped=1"
        if name == "quit":
            QTimer.singleShot(20, lambda: self.quit(0))
            return "ok quitting=1"
        if name == "screenshot":
            self.send_screenshot()
            return "ok screenshot=1"
        if name == "rotate":
            self.rotate_display()
            return "ok rotate=1"
        if name == "send-clipboard":
            self.send_clipboard()
            return "ok clipboard=1"
        if name == "send-image":
            if not argument:
                return "error missing-path"
            self._push_files([Path(argument).expanduser()])
            return "ok image=1"
        if name == "send-file":
            if not argument:
                return "error missing-path"
            path = Path(argument).expanduser()
            if not path.is_file():
                return "error not-a-file"
            self._send_files([path])
            return "ok file=1"
        if name == "browse-files":
            QTimer.singleShot(0, self.browse_phone_files)
            return "ok browse=1"
        if name == "mic":
            mode = argument.strip().lower()
            if mode not in ("", "on", "off", "toggle"):
                return "error mic-mode"
            enabled = (not self.microphone.active) if mode in ("", "toggle") else mode == "on"
            self.set_microphone_enabled(enabled)
            return f"ok microphone={'on' if self.microphone.active else 'off'}"
        if name == "ping":
            return "pong"
        return "error unknown-command"

    def stop_until_unplugged(self) -> None:
        log.info("Stopping until the phone is unplugged")
        try:
            paths.disabled_marker().touch()
        except OSError as exc:
            log.warning("Could not write stop marker: %s", exc)
        QTimer.singleShot(30, lambda: self.quit(0))

    def open_settings(self) -> None:
        path = paths.config_file()
        if not path.exists():
            config.write_default(path)
        try:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            log.warning("Could not open settings: %s", exc)

    def _send_key(self, keycode: int, label: str) -> None:
        binary = paths.adb_bin()
        if not binary:
            log.warning("adb not found; cannot send %s", label)
            return
        command = [
            str(binary),
            "-s",
            self.serial,
            "shell",
            "input",
            "keyevent",
            str(keycode),
        ]
        log.info("Sending %s to phone (keyevent %s)", label, keycode)
        try:
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=util.process_env([binary.parent]),
            )
        except OSError as exc:
            log.warning("Could not send %s: %s", label, exc)

    def fit_to_phone(self) -> None:
        aspect = None
        if self.x11 is not None and self.scrcpy_window is not None:
            try:
                current = self.x11.geometry(self.scrcpy_window)
                if current.height:
                    aspect = current.width / current.height
            except Exception:
                pass
        if aspect is None:
            width, height = self._read_phone_size()
            aspect = width / height
        self._aspect = aspect
        self.layout = compute_layout(self.screen_rect, self._aspect, self.cfg)
        log.info("Fitting panel to mirror aspect %.3f", aspect)
        self._install_hook()
        self._apply_state(activate=False)

    def rotate_display(self) -> None:
        if self._quitting or self._animating:
            return
        self._manual_rotate_pending = True
        QTimer.singleShot(2500, self._clear_rotate_pending)
        log.info("Rotating mirrored display")
        if not self.visible:
            self._toggle_visible(True, activate=True)
            QTimer.singleShot(400, self._send_rotate_shortcut)
        else:
            self._send_rotate_shortcut()

    def _clear_rotate_pending(self) -> None:
        self._manual_rotate_pending = False

    def _send_rotate_shortcut(self) -> None:
        if self._quitting or self.x11 is None or self.scrcpy_window is None:
            return
        if not self.visible:
            return
        # scrcpy handles Alt+Right itself when its window has focus.
        self._apply_windows(
            self.layout.frame,
            self.layout.panel,
            self.layout.tab_open,
            True,
            True,
        )
        QTimer.singleShot(100, self._inject_rotate)
        QTimer.singleShot(500, self._check_manual_rotation)
        QTimer.singleShot(1100, self._check_manual_rotation)

    def _inject_rotate(self) -> None:
        if self.x11 is None:
            return
        try:
            self.x11.send_shortcut("Alt_L", "Right")
            log.info("Sent rotate-right shortcut to the mirror")
        except Exception as exc:
            log.warning("Could not send rotate shortcut: %s", exc)

    def send_clipboard(self) -> None:
        if self._quitting or self._animating:
            return

        mime = self.app.clipboard().mimeData()
        if mime is not None and mime.hasImage():
            image = self.app.clipboard().image()
            if not image.isNull():
                self._push_clipboard_image(image)
                return

        log.info("Sending the PC clipboard to the phone")
        if not self.visible:
            self._toggle_visible(True, activate=True)
            QTimer.singleShot(400, self._send_clipboard_shortcut)
        else:
            self._send_clipboard_shortcut()

    def _push_clipboard_image(self, image: QImage) -> None:
        if self._push_worker is not None and self._push_worker.isRunning():
            util.notify("Image transfer busy", "An image transfer is already running.", key="image-push")
            return
        temp = Path(tempfile.gettempdir()) / f"pixel-panel-clipboard-{time.time_ns()}.png"
        if not image.save(str(temp), "PNG"):
            log.warning("Could not save clipboard image to %s", temp)
            util.notify("Image transfer failed", "Could not read the image from the clipboard.", key="image-push")
            return
        log.info("PC clipboard contains an image; pushing it to the phone")
        self._push_files([temp], cleanup=[temp])

    def send_image_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self.tab,
            "Send image(s) to the phone",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.gif *.bmp)",
        )
        if files:
            self._push_files([Path(name) for name in files])

    def _push_files(self, files: list[Path], cleanup: list[Path] | None = None) -> None:
        if not files:
            return
        binary = paths.adb_bin()
        if binary is None:
            util.notify("Image transfer failed", "adb was not found.", key="image-push", urgency="critical")
            return
        if self._push_busy():
            util.notify("Image transfer busy", "An image transfer is already running.", key="image-push")
            return
        log.info("Pushing %d image(s) to the phone", len(files))
        self._push_worker = PushImagesWorker(binary, self.serial, files, cleanup)
        self._push_worker.done.connect(self._push_done)
        self._push_worker.start()

    def _push_done(self, sent: int, errors: str) -> None:
        if sent:
            body = f"{sent} image(s) saved to the phone's Pictures/PixelPanel folder."
            if errors:
                body += f"\n{errors}"
            util.notify("Image sent to phone", body, key="image-push")
            log.info("Pushed %d image(s) to the phone", sent)
        else:
            util.notify(
                "Image transfer failed",
                errors or "No images were sent.",
                key="image-push",
                urgency="critical",
            )
            log.warning("Image push failed: %s", errors)

    def _push_busy(self) -> bool:
        return any(
            worker is not None and worker.isRunning()
            for worker in (self._push_worker, self._send_worker)
        )

    def send_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self.tab,
            "Send file(s) to the phone",
            str(Path.home()),
            "All files (*)",
        )
        if files:
            self._send_files([Path(name) for name in files])

    def _send_files(self, files: list[Path]) -> None:
        if not files:
            return
        paths_to_send = [Path(path).expanduser() for path in files]
        missing = next((path for path in paths_to_send if not path.is_file()), None)
        if missing is not None:
            util.notify(
                "File transfer failed",
                f"Not a file: {missing}",
                key="file-send",
                urgency="critical",
            )
            return
        if paths.adb_bin() is None:
            util.notify(
                "File transfer failed",
                "adb was not found.",
                key="file-send",
                urgency="critical",
            )
            return
        if self._push_busy():
            util.notify(
                "File transfer busy",
                "A file transfer is already running.",
                key="file-send",
            )
            return
        log.info("Pushing %d file(s) to the phone", len(paths_to_send))
        self._send_worker = PushFilesWorker(self.serial, paths_to_send)
        self._send_worker.done.connect(self._send_done)
        self._send_worker.start()

    def _send_done(self, sent: int, errors: str) -> None:
        if sent:
            body = f"{sent} file(s) saved to the phone's Download/PixelPanel folder."
            if errors:
                body += f"\n{errors}"
            title = "File sent to phone" if sent == 1 else "Files sent to phone"
            util.notify(title, body, key="file-send")
            log.info("Pushed %d file(s) to the phone", sent)
        else:
            util.notify(
                "File transfer failed",
                errors or "No files were sent.",
                key="file-send",
                urgency="critical",
            )
            log.warning("File push failed: %s", errors)

    def browse_phone_files(self) -> None:
        if self._quitting:
            return
        dialog = PhoneFileDialog(self.serial)
        if dialog.exec() != QDialog.Accepted:
            return
        if not dialog.selected_files or dialog.destination is None:
            return
        self._pull_files(dialog.selected_files, dialog.destination)

    def _pull_files(self, remote_paths: list[str], destination: Path) -> None:
        if not remote_paths:
            return
        if paths.adb_bin() is None:
            util.notify(
                "Download failed",
                "adb was not found.",
                key="file-pull",
                urgency="critical",
            )
            return
        if self._pull_worker is not None and self._pull_worker.isRunning():
            util.notify(
                "File transfer busy",
                "A download is already running.",
                key="file-pull",
            )
            return
        log.info("Pulling %d file(s) from the phone", len(remote_paths))
        self._pull_worker = PullFilesWorker(self.serial, remote_paths, destination)
        self._pull_worker.done.connect(self._pull_done)
        self._pull_worker.start()

    def _pull_done(self, count: int, destination: str, errors: str) -> None:
        location = _friendly_path(Path(destination))
        if count:
            body = f"{count} file(s) saved to {location}."
            if errors:
                body += f"\n{errors}"
            title = "File downloaded" if count == 1 else "Files downloaded"
            util.notify(title, body, key="file-pull")
            log.info("Pulled %d file(s) from the phone", count)
        else:
            util.notify(
                "Download failed",
                errors or "No files were downloaded.",
                key="file-pull",
                urgency="critical",
            )
            log.warning("File pull failed: %s", errors)

    def send_screenshot(self) -> None:
        binary = paths.adb_bin()
        if binary is None:
            util.notify("Screenshot failed", "adb was not found.", key="screenshot", urgency="critical")
            return
        if self._screenshot_worker is not None and self._screenshot_worker.isRunning():
            return
        log.info("Capturing a phone screenshot")
        self._screenshot_worker = ScreenshotWorker(binary, self.serial)
        self._screenshot_worker.done.connect(self._screenshot_done)
        self._screenshot_worker.start()

    def _screenshot_done(self, ok: bool, data: bytes, error: str) -> None:
        if not ok:
            log.warning("Screenshot failed: %s", error)
            util.notify("Screenshot failed", error or "Could not capture the phone screen.", key="screenshot")
            return
        pictures = Path.home() / "Pictures" / "Pixel Panel"
        try:
            pictures.mkdir(parents=True, exist_ok=True)
            path = pictures / f"pixel-{datetime.now():%Y%m%d-%H%M%S}.png"
            path.write_bytes(data)
        except OSError as exc:
            log.warning("Could not save screenshot: %s", exc)
            util.notify("Screenshot failed", f"Could not save the image: {exc}", key="screenshot")
            return
        image = QImage.fromData(data, "PNG")
        if not image.isNull():
            self.app.clipboard().setImage(image)
        log.info("Screenshot saved to %s", path)
        util.notify("Phone screenshot copied", f"Saved {path.name} and copied it to the PC clipboard.", key="screenshot")

    def _poll_battery(self) -> None:
        if self._quitting:
            return
        binary = paths.adb_bin()
        if binary is None:
            self.tab.set_battery(None, False)
            return
        try:
            result = subprocess.run(
                [str(binary), "-s", self.serial, "shell", "dumpsys", "battery"],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            output = result.stdout
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.debug("Could not read battery state: %s", exc)
            self.tab.set_battery(None, False)
            return
        level_match = re.search(r"^\s*level:\s*(\d+)", output, re.MULTILINE)
        status_match = re.search(r"^\s*status:\s*(\d+)", output, re.MULTILINE)
        charging = bool(re.search(r"^\s*(AC|USB|Wireless) powered:\s*true", output, re.MULTILINE))
        if status_match:
            charging = charging or int(status_match.group(1)) in (2, 5)
        level = int(level_match.group(1)) if level_match else None
        self.tab.set_battery(level, charging)

    def _poll_notifications(self) -> None:
        if self._quitting or not self.cfg.mirror_notifications:
            return
        binary = paths.adb_bin()
        if binary is None:
            return
        try:
            result = subprocess.run(
                [str(binary), "-s", self.serial, "shell", "dumpsys", "notification", "--noredact"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.debug("Could not read notifications: %s", exc)
            return

        items = notifications.parse_notifications(result.stdout)
        current = {
            item.key: (item.title, item.text, item.package)
            for item in items
        }
        if not self._notifications_initialized:
            self._notifications_seen = current
            self._notifications_initialized = True
            log.info("Notification mirroring ready (%d active)", len(current))
            return

        for key, (title, text, package) in current.items():
            if self._notifications_seen.get(key) == (title, text, package):
                continue
            display = title or text or package
            body = text if text and text != display else package
            digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
            util.notify(f"Phone: {display}", body, key=f"note-{digest}")
            log.info("Mirrored notification from %s: %s", package, display)
        self._notifications_seen = current

    def toggle_microphone(self) -> None:
        self.set_microphone_enabled(not self.microphone.active)

    def set_microphone_enabled(self, enabled: bool) -> None:
        if self._quitting or enabled == self.microphone.active:
            return
        if enabled:
            log.info("Enabling the phone microphone")
            ok, detail = self.microphone.enable()
            if ok:
                self.tab.set_microphone(True)
                util.notify(
                    "Phone microphone on",
                    f"Select “{detail}” as the input device in your app.",
                    key="microphone",
                )
            else:
                self.tab.set_microphone(False)
                log.warning("Phone microphone failed: %s", detail)
                util.notify(
                    "Phone microphone unavailable",
                    detail,
                    key="microphone",
                    urgency="critical",
                )
        else:
            self.microphone.disable()
            self.tab.set_microphone(False)
            util.notify(
                "Phone microphone off",
                "The virtual microphone was removed.",
                key="microphone",
            )

    def _send_clipboard_shortcut(self) -> None:
        if self._quitting or self.x11 is None or self.scrcpy_window is None:
            return
        if not self.visible:
            return
        # Focus scrcpy so it handles its own paste shortcut.
        self._apply_windows(
            self.layout.frame,
            self.layout.panel,
            self.layout.tab_open,
            True,
            True,
        )
        QTimer.singleShot(100, self._inject_clipboard)

    def _inject_clipboard(self) -> None:
        if self.x11 is None:
            return
        try:
            self.x11.send_shortcut("Alt_L", "v")
            log.info("Sent clipboard-paste shortcut to the mirror")
        except Exception as exc:
            log.warning("Could not send clipboard shortcut: %s", exc)

    def _check_manual_rotation(self) -> None:
        if self.x11 is None or self.scrcpy_window is None:
            return
        try:
            current = self.x11.geometry(self.scrcpy_window)
        except Exception:
            return
        if current.height:
            self._adopt_aspect(current.width / current.height)

    def _on_signal(self, signum, frame) -> None:
        del frame
        log.info("Received signal %s", signum)
        self._signal = True

    def _check_signal(self) -> None:
        if self._signal:
            self._signal = False
            self.quit(0)

    # -- shutdown ------------------------------------------------------

    def quit(self, code: int = 0) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._exit_code = code
        self._cleanup()
        self.app.exit(code)

    def _cleanup(self) -> None:
        if getattr(self, "_cleaned", False):
            return
        self._cleaned = True
        for name in ("find_timer", "process_timer", "watch_timer", "signal_timer", "battery_timer", "notification_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        try:
            self.microphone.disable()
        except Exception:
            pass
        try:
            self.server.close()
        except Exception:
            pass
        try:
            paths.socket_path().unlink(missing_ok=True)
        except OSError:
            pass
        try:
            self.kwin.uninstall_hook()
            self.kwin.close()
        except Exception:
            pass
        if self.scrcpy is not None and self.scrcpy.poll() is None:
            log.info("Stopping scrcpy")
            try:
                self.scrcpy.send_signal(signal.SIGINT)
                self.scrcpy.wait(timeout=2.5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    self.scrcpy.terminate()
                    self.scrcpy.wait(timeout=1.5)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    try:
                        self.scrcpy.kill()
                    except ProcessLookupError:
                        pass
        self.scrcpy = None
        for worker in (
            self._screenshot_worker,
            self._push_worker,
            self._send_worker,
            self._pull_worker,
        ):
            if worker is not None and worker.isRunning():
                worker.wait(2500)
        try:
            self.tab.close()
        except Exception:
            pass
        try:
            self.frame.close()
        except Exception:
            pass
        if self.x11 is not None:
            self.x11.close()
        log.info("Panel stopped")


def _pick_serial(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    try:
        devices = adb.devices()
    except adb.AdbError as exc:
        log.error("Could not query adb: %s", exc)
        return None
    for serial, state in devices.items():
        if state == "device":
            return serial
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pixel-panel", description="Show the phone side panel")
    parser.add_argument("--serial", help="adb serial of the phone")
    parser.add_argument("--verbose", action="store_true", help="verbose logging")
    args = parser.parse_args(argv)
    util.setup_logging(args.verbose)

    existing = panel_control.send("status", timeout=0.4)
    if existing is not None:
        log.info("Pixel Panel is already running; showing it")
        panel_control.send("show")
        return 0

    serial = _pick_serial(args.serial or os.environ.get("PIXEL_PANEL_SERIAL"))
    if not serial:
        log.error("No authorized Android device found")
        return 1

    app = QApplication([sys.argv[0]])
    app.setApplicationName("Pixel Panel")
    app.setDesktopFileName("pixel-panel")
    app.setQuitOnLastWindowClosed(False)

    try:
        Panel(app, serial)
    except Exception as exc:
        log.exception("Could not start the panel: %s", exc)
        util.notify("Pixel Panel", f"Could not start: {exc}", key="error", urgency="critical")
        return 2
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
