# Pixel Panel

A phone mirror that pops out from the right edge of your KDE Plasma desktop
when you plug in an Android phone, and slides away when you unplug it. The
mirror is framed as a phone, with a control handle, battery gauge, clipboard
and screenshot tools, notification mirroring, and an optional virtual
microphone.

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

<p align="center">
  <img src="docs/pixel-panel.png" width="360" alt="Pixel Panel showing a real Pixel 10 home screen inside a phone-shaped side panel with its control handle">
</p>

<p align="center"><sub>Real Pixel 10 running Android 17, mirrored into the panel.</sub></p>

The handle stays at the screen edge. Click it to slide the panel in or out, or
right-click it for more options.

> Not affiliated with Google, Android, KDE, or Genymobile/scrcpy.

## Features

- **Plug and play:** a small always-on watcher notices the phone and starts
  the panel. Unplugging stops scrcpy and closes everything.
- **Lightweight when idle:** the watcher blocks on `udev` and does not poll adb
  while no Google phone is attached.
- **Real control:** the panel is [scrcpy](https://github.com/Genymobile/scrcpy),
  so mouse, touch, scrolling, keyboard input, clipboard sync, drag-and-drop APK
  installs, and audio forwarding all work.
- **Docked, not floating randomly:** KWin scripting positions the window at the
  right edge, above other windows, on all virtual desktops if you want.
- **Slides away:** collapsing slides the mirror off the right edge instead of
  minimising it toward the taskbar. The handle stays at the edge.
- **On-handle buttons:** power/wake, volume up/down, rotate, clipboard push,
  and screenshot capture — available even while collapsed. A small battery
  gauge sits at the top.
- **Phone body:** the mirror is framed in a rounded bezel with a camera hole,
  side rails and speaker grille instead of appearing as a plain rectangle.
- **Clipboard:** push text or an image from the PC clipboard to the phone.
  Copying text on the phone still syncs back automatically.
- **Screenshots:** one button captures the phone screen to the PC clipboard and
  saves it under `~/Pictures/Pixel Panel`.
- **File transfer:** send files from the PC to the phone's
  `Download/PixelPanel` folder, or browse the phone's storage in a dialog and
  download selected files to a folder on the PC.
- **Notification mirroring:** phone notifications appear as desktop
  notifications while the panel is open.
- **Phone microphone:** opt-in toggle that exposes the phone mic as a PipeWire
  source on the PC.
- **Rotation lock:** apps and phone rotation no longer resize the panel. Use
  the rotate button when you want to turn the mirrored view.
- **Configurable:** panel width, screen, audio, keep-awake, screen-off, extra
  scrcpy flags, and more.

## Requirements

- **Fedora KDE Plasma 6 on Wayland** was the target and is what this was built
  and tested on. Other KDE Plasma 6 distributions should work. The edge
  docking uses KWin scripting, so GNOME and other desktops are not supported.
- Python 3.11+ with `PySide6`, `pyudev`, and `dbus-python`. On Fedora:
  `sudo dnf install python3-pyside6 python3-pyudev python3-dbus`
- `notify-send` (usually installed with the desktop).
- Optional for the phone-microphone feature: PipeWire with `pactl` (standard on
  Fedora KDE).
- An Android phone with **USB debugging** enabled.
- USB access for adb. Fedora often grants this automatically; if adb reports
  `no permissions`, the installer can add a one-time udev rule.

scrcpy 5.1 (with adb) is downloaded and bundled by the installer, so you do not
need a system scrcpy package.

## Install

Clone or download this repository, then from its directory:

```bash
cd pixel-panel
./install.sh
```

The installer will:

1. Copy the app to `~/.local/share/pixel-panel`.
2. Create a Python virtualenv and install `python-xlib`.
3. Download the official scrcpy 5.1 Linux build (includes adb).
4. Install a systemd user service that watches for the phone.
5. Check whether adb can already access the phone; only add the optional USB
   udev rule if it cannot.

If the installer says the udev rule is missing and adb cannot see the phone,
run the USB rule step with sudo:

```bash
sudo ./install.sh --udev-only
```

Then **unplug and replug the phone** so the new rule applies. On many Fedora
systems this step is not needed because the default `uaccess` rules already
grant access to Android devices.

## Phone setup

1. On the Pixel: **Settings → About phone**, tap **Build number** seven times.
2. **Settings → System → Developer options**, turn on **USB debugging**.
3. Plug the phone into the computer and unlock it.
4. Tap **Allow** on the "Allow USB debugging?" prompt.

If you never see the prompt, go to **Developer options → Revoke USB debugging
authorizations**, unplug, replug, and unlock the phone.

The panel should pop out automatically. If it does not, run:

```bash
pixel-panel doctor
```

## Using it

| Action | What to do |
|---|---|
| Show / hide panel | Click the handle at the right edge; it slides in/out |
| Power / wake phone | Click the power icon on the handle |
| Volume up/down | Click the speaker icons on the handle |
| Rotate the mirror 90° | Click the circular-arrow icon on the handle |
| Send PC clipboard to phone | Click the overlapping-pages icon (text or image; text is also pasted) |
| Copy phone screenshot to PC | Click the camera icon |
| Send image file to phone | Right-click → **Send image file to phone…** |
| Send files to phone | Right-click → **Send file(s) to phone…** |
| Browse & download phone files | Right-click → **Browse & download phone files…** |
| Phone microphone on/off | Right-click → **Turn phone microphone on/off** |
| More options | Right-click the handle |
| Fit after rotating the phone | Right-click → **Fit to phone screen** |
| Stop until unplugged | Right-click → **Stop until unplugged** |
| Show/hide from a terminal | `pixel-panel toggle` |
| Diagnose | `pixel-panel doctor` |
| Logs | `journalctl --user -u pixel-panel-watcher -f` |

Terminal extras:

```bash
pixel-panel screenshot                 # phone screenshot -> PC clipboard
pixel-panel send-clipboard             # PC clipboard -> phone
pixel-panel send-image ~/pic.png       # image -> phone Pictures/PixelPanel
pixel-panel send-file ~/report.pdf     # any file -> phone Download/PixelPanel
pixel-panel browse-files               # open the phone file browser dialog
pixel-panel rotate                     # rotate the mirrored display 90°
pixel-panel mic on|off                 # virtual phone microphone
```

When the panel opens, the phone mirror may take keyboard focus. That makes
typing into the phone immediate; click another desktop window to give focus
back to it.

The clipboard button sends **text** from the PC clipboard to the phone
clipboard and presses paste, so it lands in the focused phone field. If the
clipboard holds an **image**, it is copied to the phone's
`Pictures/PixelPanel` folder instead. The opposite direction is automatic for
text: copy on the phone and it appears on the desktop. Use the camera button
to pull a screenshot as an image.

The battery gauge at the top of the handle fills with the phone's charge level
and turns blue while charging. The camera button saves a full-resolution
screenshot under `~/Pictures/Pixel Panel` and puts it on the PC clipboard.

### File transfer

Right-click the handle → **Send file(s) to phone…** to pick one or more files.
They are copied to `/sdcard/Download/PixelPanel` (shown as
`Download/PixelPanel` in the phone's Files app). Existing names are preserved;
a new copy gets a ` (1)`, ` (2)`, and so on. From a terminal,
`pixel-panel send-file ~/report.pdf` does the same.

Right-click the handle → **Browse & download phone files…** (or run
`pixel-panel browse-files`) to open a file browser for the phone. Use the
**Places** list or the **Folder** field to navigate, double-click a folder to
open it, and select one or more files. Click **Download…**, then choose a
folder on the PC (it defaults to `~/Downloads`). Transfers run in the
background, and a downloaded file never overwrites an existing local file —
it is saved as `name (1).ext` instead. Double-clicking a file or pressing Enter
on it also starts the download.

### Optional keyboard shortcut

KDE System Settings → **Shortcuts** → **Add New** → **Command**:

```text
Command: ~/.local/bin/pixel-panel toggle
```

Then assign a key.

## Configuration

Edit `~/.config/pixel-panel/config.toml` (or right-click the handle →
**Settings…**). Changes are read when the panel next opens; to apply them
immediately, run `pixel-panel stop` and then `pixel-panel toggle`.

| Setting | Default | Meaning |
|---|---|---|
| `panel_width` | `420` | Panel width in desktop pixels. It shrinks if needed to fit the screen. |
| `panel_height_fraction` | `0.92` | Maximum fraction of screen height the panel may use. |
| `tab_width` / `tab_height` | `32` / `280` | Size of the edge handle and its buttons. |
| `start_open` | `true` | Open automatically when the phone is plugged in. |
| `audio` | `true` | Forward phone audio to the computer and mute the phone. Set to `false` to keep audio on the phone. |
| `stay_awake` | `true` | Keep the phone awake while plugged in. |
| `turn_screen_off` | `false` | Turn the physical phone screen off while mirroring. |
| `all_desktops` | `true` | Show the panel on every virtual desktop. |
| `lock_orientation` | `true` | Keep the panel fixed when the phone/app changes orientation. Use the handle's rotate button for manual rotation. |
| `mirror_notifications` | `true` | Show phone notifications as desktop notifications. |
| `screen` | `"primary"` | `"primary"` or an output name from `kscreen-doctor -o`. |
| `scrcpy_args` | `[]` | Extra scrcpy flags, e.g. `["--max-fps=60"]`. |
| `stop_adb_on_unplug` | `false` | Also stop the adb server on unplug. Leave off if you use adb for development. |

## Phone microphone

Right-click the handle and choose **Turn phone microphone on** (or run
`pixel-panel mic on`). A PipeWire source named **Pixel-10-Microphone** (the
model name is detected automatically) appears under **Sources** for
applications and Plasma's audio settings. Select it as the input device
wherever you need it.

KDE's Audio Volume applet hides virtual devices by default. Open the applet's
hamburger menu (☰) and enable **Show virtual devices** if the microphone does
not appear in its Input Devices list. The **Pixel-Mic-Sink** entry under Output
Devices is the internal routing sink and is expected. Reopen the applet (or
the target application) after enabling it so the device list refreshes.

The mic mode is opt-in; it runs a second, audio-only scrcpy instance and
removes the virtual source when turned off or unplugged. Media audio forwarding
continues independently. `pixel-panel mic off` disables it.

## Notifications

While the panel is open, new phone notifications are mirrored to the desktop.
The dump is read over adb; no companion app or notification-listener permission
is needed. It is display-only (dismissing the desktop notification does not
dismiss the phone one), and some sensitive notifications may be redacted by
Android. Set `mirror_notifications = false` to disable it.

## How it works

```text
udev plug event
      │
      ▼
pixel-panel-watcher (always running, idle at ~0% CPU)
      │  waits for adb state "device"
      ▼
pixel-panel panel process (only while connected)
      ├── starts bundled adb + scrcpy (XWayland)
      ├── creates the phone bezel, edge handle, and battery polling
      ├── handles clipboard/image/screenshot/file transfer/mic extras
      └── tells KWin to dock/minimise the scrcpy windows
      │
udev unplug event
      ▼
panel stops, scrcpy stops, handle disappears
```

KWin on Wayland does not let X11 clients move themselves, so the panel loads
tiny KWin scripts through D-Bus to set `frameGeometry`, `keepAbove`,
`skipTaskbar`, and `minimized`. The mirror itself is started with
`--capture-orientation=@` so app-driven phone rotation does not resize the
panel; the rotate button sends scrcpy's rotate-display shortcut.

The watcher only checks adb while a Google USB device (vendor ID `18d1`) is
present. It does not keep the adb server alive when nothing is connected.

## Troubleshooting

### `pixel-panel doctor`

This prints the scrcpy/adb paths, udev rule status, service state, connected adb
devices, KWin scripting availability, Python imports, and the effective config.

### "no permissions" or no device in `adb devices`

The USB udev rule is missing or was installed after the phone was plugged in:

```bash
sudo ./install.sh --udev-only
```

Then unplug/replug. Check with:

```bash
~/.local/share/pixel-panel/vendor/scrcpy/adb devices
```

If `pixel-panel doctor` says adb already has access, the rule is optional.

### The phone is connected but the panel never appears

- Is USB debugging actually enabled? **Developer options → USB debugging**.
- Did you tap **Allow** on the phone? Unlock it; the prompt may be behind the
  lock screen.
- Try a different USB cable/port. Some cables are charge-only.
- On the phone, change the USB mode to **File transfer** temporarily.
- Check the watcher log:

  ```bash
  journalctl --user -u pixel-panel-watcher -n 80
  ```

### The panel appears but is not docked at the edge

KWin scripting must be available. `pixel-panel doctor` reports it. This app is
designed for KDE Plasma; other desktops may show the panel wherever the
compositor decides.

### An app rotates the phone and the panel stays portrait/sideways

That is intentional: capture orientation is locked so apps cannot resize the
panel. Click the circular-arrow button on the handle to rotate the mirrored
view 90° at a time. Set `lock_orientation = false` if you prefer the old
follow-the-device behaviour.

### The panel is on the wrong monitor

Set `screen` to the output name from `kscreen-doctor -o` in the config file.

### The panel is the wrong shape after rotating the phone

Right-click the handle → **Fit to phone screen**. Automatic detection also tries
to adapt when scrcpy reports a changed window aspect.

### Audio does not work

Audio forwarding is on by default. In your desktop mixer, scrcpy appears as a
playback stream named **scrcpy**. Check that it is not muted and is routed to
the output you expect (e.g. with `pavucontrol` or Plasma's audio settings).

Scrcpy's default `--audio-source=output` mutes the phone while forwarding, so
sound should come out of the PC only. If you deliberately want both, add
`--audio-dup` to `scrcpy_args`. If audio capture fails on your device, set
`audio = false` in the config.

### Images don't appear in the phone's gallery

They are copied to `Pictures/PixelPanel`. Open the Files app or wait for a media
scan. Pushing an image does not put it on the phone clipboard (Android does not
allow text-only adb access to image clips); use it from the gallery instead.

### Notifications aren't appearing

Mirroring only shows notifications that arrive *after* the panel opens;
existing and ongoing/system notifications are skipped. Some apps mark their
notifications sensitive and Android may redact them. Set
`mirror_notifications = false` to turn it off.

### The phone microphone source isn't listed

Run `pixel-panel mic on`, then check:

```bash
wpctl status | grep -i pixel_mic
```

It appears under **Sources** as `Pixel-10-Microphone` (or your phone model).
KDE's Audio Volume applet hides virtual devices by default: open the hamburger
menu (☰) and enable **Show virtual devices**. Some apps cache their device
list; restart the app or pick the source in Plasma's audio settings.
`pixel-panel mic off` removes it.

### Lock screen goes black when entering a PIN/password

Android marks the credential-entry screen as **secure**, so it is excluded from
screen capture. scrcpy receives black frames there; this is an Android security
feature, not a Pixel Panel bug, and it cannot be bypassed from the computer.

Use the phone's fingerprint/face sensor, or enter the PIN on the phone itself.
If you often mirror from the same place, Android's **Smart Lock** (trusted
place/device) avoids most locked-screen interactions.

If the mirror shows only the wallpaper because the phone display is asleep, use
the power button on the handle (or right-click → **Wake phone screen**).

### Service management

```bash
systemctl --user status pixel-panel-watcher
systemctl --user restart pixel-panel-watcher
systemctl --user stop pixel-panel-watcher
```

## Uninstall

```bash
cd pixel-panel
./uninstall.sh
```

This keeps your config. Use `--purge` to remove it too. The USB rule is left in
place by default; the script prints the command to remove it.

## Security notes

- USB debugging gives a computer broad control over the phone. Only authorize
  computers you trust.
- The udev rule uses `TAG+="uaccess"`, which grants the currently logged-in
  desktop user access to Google USB devices; it does not make the device
  world-writable.
- `pixel-panel stop` closes the mirror until the next unplug. Unplugging stops
  adb/scrcpy and removes the panel entirely.
- adb's authorization key is normally stored at `~/.android/adbkey`.

## Development

Install the test dependency in a virtualenv and run the suite:

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

The `tools/` directory contains a mock scrcpy window and a fake adb script used
to test the whole panel flow without a phone:

```bash
XDG_RUNTIME_DIR=/tmp/pp-runtime \
PIXEL_PANEL_MOCK_SCREEN=1080x2424 \
PIXEL_PANEL_SCRCPY=$PWD/tools/mock_scrcpy \
PIXEL_PANEL_ADB=$PWD/tools/mock_adb \
PYTHONPATH=$PWD \
python3 -m pixel_panel.panel --serial MOCK
```

Use any Python with PySide6, pyudev, dbus, and python-xlib available.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development workflow and
[SECURITY.md](SECURITY.md) for the security model.

## Contributing

Pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md), keep
the KDE-specific behavior intact, and include a test or a manual test note for
GUI changes.

## License

MIT. See [LICENSE](LICENSE).

## Known limitations

- Docking is KDE Plasma/KWin specific.
- USB only; no wireless adb.
- One phone at a time.
- File transfer copies adb-accessible files; Android's protected system and
  app-private directories are not readable without root. Transfers have no
  progress bar or cancel button yet.
- Notification mirroring is display-only (no dismiss/actions) and some
  notifications are redacted by Android.
- The phone microphone is an opt-in PipeWire source; main media audio keeps
  forwarding independently.
- Built and tested on Fedora 44 KDE Plasma 6 Wayland with a physical Google
  Pixel 10 running Android 17. scrcpy 5.1 is bundled.
