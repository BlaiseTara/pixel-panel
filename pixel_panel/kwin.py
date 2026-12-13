"""Control KWin window placement through its scripting D-Bus interface.

KWin ignores X11 move requests on Wayland, but a tiny KWin script can set a
window's ``frameGeometry``.  Each action loads a fresh one-shot script, runs it,
and unloads it shortly afterwards.
"""

from __future__ import annotations

import json
import logging
import os
from itertools import count

from . import paths
from .metrics import Rect

log = logging.getLogger(__name__)

HOOK_NAME = "pixel-panel-dock"


class KWinError(RuntimeError):
    pass


class KWin:
    def __init__(self) -> None:
        self._bus = None
        self._scripting = None
        self._loaded: set[str] = set()
        self._counter = count(1)

    def _connect(self):
        if self._scripting is not None:
            return self._scripting
        try:
            import dbus
        except ImportError as exc:  # pragma: no cover - depends on install
            raise KWinError("python-dbus is not installed") from exc

        try:
            self._bus = dbus.SessionBus()
            obj = self._bus.get_object("org.kde.KWin", "/Scripting")
            self._scripting = dbus.Interface(obj, "org.kde.kwin.Scripting")
        except Exception as exc:
            self._bus = None
            self._scripting = None
            raise KWinError(f"KWin scripting is unavailable: {exc}") from exc
        return self._scripting

    def available(self) -> bool:
        try:
            self._connect()
            return True
        except KWinError:
            return False

    def _write(self, name: str, source: str) -> str:
        path = paths.runtime_dir() / f"kwin-{name}.js"
        path.write_text(source, encoding="utf-8")
        return str(path)

    def _run(self, name: str, source: str) -> None:
        scripting = self._connect()
        path = self._write(name, source)
        try:
            if bool(scripting.isScriptLoaded(name)):
                scripting.unloadScript(name)
            script_id = int(
                self._bus.call_blocking(
                    "org.kde.KWin",
                    "/Scripting",
                    "org.kde.kwin.Scripting",
                    "loadScript",
                    "ss",
                    (path, name),
                )
            )
            if script_id < 0:
                raise KWinError(f"KWin refused to load script {name}")
            script = self._bus.get_object("org.kde.KWin", f"/Scripting/Script{script_id}")
            import dbus

            dbus.Interface(script, "org.kde.kwin.Script").run()
            self._loaded.add(name)
        except KWinError:
            raise
        except Exception as exc:
            raise KWinError(f"KWin script failed: {exc}") from exc

    def unload(self, name: str) -> None:
        self._loaded.discard(name)
        try:
            if self._scripting is not None and bool(self._scripting.isScriptLoaded(name)):
                self._scripting.unloadScript(name)
        except Exception as exc:
            log.debug("Could not unload KWin script %s: %s", name, exc)
        try:
            (paths.runtime_dir() / f"kwin-{name}.js").unlink(missing_ok=True)
        except OSError:
            pass

    def close(self) -> None:
        for name in list(self._loaded):
            self.unload(name)
        self._loaded.clear()

    @staticmethod
    def _rect(rect: Rect) -> str:
        return (
            f"{{ x: {rect.x}, y: {rect.y}, "
            f"width: {rect.width}, height: {rect.height} }}"
        )

    def _script(
        self,
        scrcpy_caption: str,
        frame_caption: str,
        tab_caption: str,
        panel: Rect,
        frame: Rect,
        tab: Rect,
        visible: bool,
        activate: bool,
        all_desktops: bool,
        hook: bool = False,
    ) -> str:
        scrcpy = json.dumps(scrcpy_caption)
        frame_name = json.dumps(frame_caption)
        tab_name = json.dumps(tab_caption)
        minimized = "false" if visible else "true"
        activate_js = "true" if (visible and activate) else "false"
        sticky = "true" if all_desktops else "false"
        minimized_line = "" if hook else f"w.minimized = {minimized};"

        apply_body = f"""
        var scrcpyCaption = {scrcpy};
        var frameCaption = {frame_name};
        var tabCaption = {tab_name};
        function applyPixelPanel() {{
            var windows = workspace.windowList();
            var scrcpyWin = null;
            var frameWin = null;
            var tabWin = null;
            for (var i = 0; i < windows.length; ++i) {{
                var w = windows[i];
                if (w.caption === scrcpyCaption) {{
                    scrcpyWin = w;
                    w.keepAbove = true;
                    w.skipTaskbar = true;
                    w.skipSwitcher = true;
                    w.onAllDesktops = {sticky};
                    w.frameGeometry = {self._rect(panel)};
                    {minimized_line}
                    if ({activate_js}) {{
                        workspace.activeWindow = w;
                    }}
                }} else if (w.caption === frameCaption) {{
                    frameWin = w;
                    w.keepAbove = true;
                    w.skipTaskbar = true;
                    w.skipSwitcher = true;
                    w.onAllDesktops = {sticky};
                    w.frameGeometry = {self._rect(frame)};
                    {minimized_line}
                }} else if (w.caption === tabCaption) {{
                    tabWin = w;
                    w.keepAbove = true;
                    w.skipTaskbar = true;
                    w.skipSwitcher = true;
                    w.onAllDesktops = {sticky};
                    w.frameGeometry = {self._rect(tab)};
                }}
            }}
            if (scrcpyWin) workspace.raiseWindow(scrcpyWin);
            if (frameWin) workspace.raiseWindow(frameWin);
            if (tabWin) workspace.raiseWindow(tabWin);
        }}
        """

        if hook:
            return (
                "(function() {\n"
                + apply_body
                + """
                function isMine(w) {
                    return !!w && (w.caption === scrcpyCaption
                        || w.caption === frameCaption
                        || w.caption === tabCaption);
                }
                workspace.windowAdded.connect(function(w) {
                    if (isMine(w)) applyPixelPanel();
                });
                workspace.windowActivated.connect(function(w) {
                    if (w && w.caption === scrcpyCaption) {
                        var windows = workspace.windowList();
                        for (var i = 0; i < windows.length; ++i) {
                            if (windows[i].caption === frameCaption
                                || windows[i].caption === tabCaption) {
                                workspace.raiseWindow(windows[i]);
                            }
                        }
                    }
                });
                applyPixelPanel();
                })();
                """
            )

        return (
            "(function() {\n"
            + apply_body
            + """
            applyPixelPanel();
            })();
            """
        )

    def apply(
        self,
        scrcpy_caption: str,
        frame_caption: str,
        tab_caption: str,
        panel: Rect,
        frame: Rect,
        tab: Rect,
        visible: bool,
        activate: bool = False,
        all_desktops: bool = True,
    ) -> str:
        name = f"pixel-panel-{os.getpid()}-{next(self._counter)}"
        self._run(
            name,
            self._script(
                scrcpy_caption,
                frame_caption,
                tab_caption,
                panel,
                frame,
                tab,
                visible,
                activate,
                all_desktops,
                hook=False,
            ),
        )
        return name

    def install_hook(
        self,
        scrcpy_caption: str,
        frame_caption: str,
        tab_caption: str,
        panel: Rect,
        frame: Rect,
        tab: Rect,
        visible: bool,
        all_desktops: bool = True,
    ) -> None:
        self.unload(HOOK_NAME)
        self._run(
            HOOK_NAME,
            self._script(
                scrcpy_caption,
                frame_caption,
                tab_caption,
                panel,
                frame,
                tab,
                visible,
                False,
                all_desktops,
                hook=True,
            ),
        )

    def uninstall_hook(self) -> None:
        self.unload(HOOK_NAME)
