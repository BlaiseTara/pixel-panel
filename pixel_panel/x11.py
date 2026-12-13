"""Minimal X11 window lookup used to observe the scrcpy window."""

from __future__ import annotations

import logging
from typing import Any

from .metrics import Rect

log = logging.getLogger(__name__)


class X11Error(RuntimeError):
    pass


class X11:
    """A small wrapper around python-xlib.

    KWin owns window placement on Wayland, but scrcpy runs through XWayland,
    so Xlib is still useful for finding the window and reading its geometry.
    """

    def __init__(self) -> None:
        try:
            from Xlib import X, display
            from Xlib import Xatom
        except ImportError as exc:  # pragma: no cover - depends on install
            raise X11Error("python-xlib is not installed") from exc

        try:
            self._display = display.Display()
        except Exception as exc:
            raise X11Error(f"Cannot open X display: {exc}") from exc

        self._X = X
        self._Xatom = Xatom
        self._net_wm_name = self._display.intern_atom("_NET_WM_NAME")
        self._utf8 = self._display.intern_atom("UTF8_STRING")
        self._frame_extents = self._display.intern_atom("_NET_FRAME_EXTENTS")

    def send_shortcut(self, *keysyms: str) -> None:
        """Send a key chord to the focused X11/XWayland window."""
        try:
            from Xlib import XK
            from Xlib.ext import xtest
        except ImportError as exc:  # pragma: no cover
            raise X11Error("python-xlib XTest support is unavailable") from exc

        codes = []
        for name in keysyms:
            keysym = XK.string_to_keysym(name)
            code = self._display.keysym_to_keycode(keysym)
            if not code:
                raise X11Error(f"Unknown keysym: {name}")
            codes.append(code)

        for code in codes:
            xtest.fake_input(self._display, self._X.KeyPress, code)
        for code in reversed(codes):
            xtest.fake_input(self._display, self._X.KeyRelease, code)
        self._display.sync()

    def close(self) -> None:
        try:
            self._display.close()
        except Exception:
            pass

    def _name(self, window: Any) -> str:
        try:
            prop = window.get_full_property(self._net_wm_name, self._utf8)
            if prop:
                value = prop.value
                if isinstance(value, bytes):
                    return value.decode("utf-8", "replace")
                return str(value)
        except Exception:
            pass
        try:
            name = window.get_wm_name()
            return name.decode("utf-8", "replace") if isinstance(name, bytes) else (name or "")
        except Exception:
            return ""

    def _walk(self, window: Any):
        yield window
        try:
            children = window.query_tree().children
        except Exception:
            return
        for child in children:
            yield from self._walk(child)

    def find_window(self, title: str) -> Any | None:
        root = self._display.screen().root
        for window in self._walk(root):
            if self._name(window) == title:
                return window
        return None

    def geometry(self, window: Any) -> Rect:
        geometry = window.get_geometry()
        # get_geometry() is relative to the parent (the WM frame).  Translate
        # to root coordinates so it can be compared with Qt screen geometry.
        try:
            translated = window.translate_coords(self._display.screen().root, 0, 0)
            x, y = -translated.x, -translated.y
        except Exception:
            x, y = geometry.x, geometry.y

        left = right = top = bottom = 0
        try:
            extents = window.get_full_property(self._frame_extents, self._X.AnyPropertyType)
            if extents and len(extents.value) >= 4:
                left, right, top, bottom = (int(value) for value in extents.value[:4])
        except Exception:
            pass

        # KWin's frameGeometry is the outer frame, so compare like with like.
        return Rect(
            int(x) - left,
            int(y) - top,
            int(geometry.width) + left + right,
            int(geometry.height) + top + bottom,
        )

    def exists(self, window: Any) -> bool:
        try:
            window.get_geometry()
            return True
        except Exception:
            return False
