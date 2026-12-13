# Security

Pixel Panel gives the desktop user control of a USB-connected Android phone
through adb and scrcpy. That is powerful by design; treat it like remote control
of the phone.

## What the app does

- Watches USB devices with udev for Google/Pixel vendor ID `18d1`.
- Runs adb and scrcpy as the logged-in desktop user.
- Optionally installs a udev rule granting the active seat user access to Google
  USB devices (`TAG+="uaccess"`). This is the only root step.
- Mirrors notifications and forwards clipboard text/images while the panel is
  running. All processing is local.
- Can expose the phone microphone as a local PipeWire source while explicitly
  enabled.

## Recommendations

- Only authorize "Allow USB debugging?" on computers you trust.
- Unplug the phone or run `pixel-panel stop` when you are finished mirroring.
- The udev rule is scoped to Google vendor ID `18d1`, but it still gives the
  active desktop user access to those USB devices.
- The notification mirror reads notification dumps over adb; some apps mark
  their notifications sensitive and Android may redact them.
- The microphone toggle starts a second scrcpy instance and a local PipeWire
  source; disable it when not in use.

## Reporting a vulnerability

Please use GitHub's **Security → Report a vulnerability** flow for this
repository instead of opening a public issue. Include reproduction steps and
the affected version; do not include real device serials, notification text, or
clipboard contents.
