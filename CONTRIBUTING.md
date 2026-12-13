# Contributing to Pixel Panel

Thanks for taking a look. Pixel Panel is intentionally a small, readable app:
a udev watcher, a PySide6 panel process, and a few KWin scripts that make
scrcpy behave like a docked phone.

## Development setup

You need:

- Linux with KDE Plasma 6 (the panel is tested on Fedora 44 Wayland)
- Python 3.11+
- system Python packages: `PySide6`, `pyudev`, `dbus-python`
- `python-xlib` in the virtualenv used to run the panel
- `pw-loopback`/`pactl` if you are working on the microphone feature

On Fedora:

```bash
sudo dnf install python3-pyside6 python3-pyudev python3-dbus
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements-dev.txt
```

Run the unit tests:

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m py_compile pixel_panel/*.py
```

## Running the panel without a phone

The `tools/` directory has a mock scrcpy window and a fake adb script. This
starts the real panel, KWin docking, frame, handle, and mock screen without
touching a device:

```bash
XDG_RUNTIME_DIR=/tmp/pp-runtime \
PIXEL_PANEL_MOCK_SCREEN=1080x2424 \
PIXEL_PANEL_SCRCPY=$PWD/tools/mock_scrcpy \
PIXEL_PANEL_ADB=$PWD/tools/mock_adb \
PYTHONPATH=$PWD \
python3 -m pixel_panel.panel --serial MOCK
```

Use a separate `XDG_RUNTIME_DIR` so it does not collide with an installed
panel's control socket. Stop it with Ctrl+C or `pkill -f pixel_panel.panel`.

## Code layout

- `pixel_panel/watcher.py` — udev watcher and adb state machine
- `pixel_panel/panel.py` — panel process, handle, frame, clipboard, screenshots
- `pixel_panel/kwin.py` — one-shot KWin scripts and the docking hook
- `pixel_panel/metrics.py` — phone/frame geometry
- `pixel_panel/microphone.py` — PipeWire virtual microphone
- `pixel_panel/notifications.py` — notification dump parser
- `install.sh` / `uninstall.sh` — user-local installation

## Pull requests

- Keep changes focused and explain the user-visible behavior.
- Add unit tests for parsers/geometry/state-machine changes.
- For GUI changes, include a short manual test note (and a screenshot if it
  changes the frame or handle).
- Do not commit `vendor/`, virtualenvs, downloaded scrcpy tarballs, device
  serials, personal screenshots, or logs.
- Keep the app user-local; the only root step is the optional USB udev rule.

## Reporting bugs

Include:

- distro, KDE Plasma version, session type (Wayland/X11)
- phone model and Android version
- scrcpy version (`pixel-panel doctor`)
- relevant `journalctl --user -u pixel-panel-watcher` lines
- whether the issue happens with the mock panel or only a real phone

Please read [SECURITY.md](SECURITY.md) before sharing logs; remove serial
numbers or personal notification text.
