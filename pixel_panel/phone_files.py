"""Browse and transfer files between the phone and the PC over adb."""

from __future__ import annotations

import logging
import posixpath
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import quote

from . import adb

log = logging.getLogger(__name__)

REMOTE_STORAGE = "/sdcard"
REMOTE_DOWNLOAD_DIR = "/sdcard/Download/PixelPanel"
LIST_TIMEOUT = 10.0
PUSH_TIMEOUT = 1800.0
PULL_TIMEOUT = 1800.0

# Quick places shown in the phone file browser, in display order.
PLACES: tuple[tuple[str, str], ...] = (
    ("Download", "/sdcard/Download"),
    ("Pictures", "/sdcard/Pictures"),
    ("DCIM (Camera)", "/sdcard/DCIM"),
    ("Documents", "/sdcard/Documents"),
    ("Music", "/sdcard/Music"),
    ("Movies", "/sdcard/Movies"),
    ("Internal storage", REMOTE_STORAGE),
)


@dataclass(frozen=True)
class PhoneEntry:
    name: str
    is_dir: bool


def normalize_remote_path(path: str) -> str:
    """Return an absolute, normalized phone path; relative paths start in /sdcard."""

    cleaned = (path or "").strip()
    if not cleaned:
        return REMOTE_STORAGE
    if not cleaned.startswith("/"):
        cleaned = f"{REMOTE_STORAGE}/{cleaned}"
    return posixpath.normpath("/" + cleaned.lstrip("/"))


def join_remote(directory: str, name: str) -> str:
    base = normalize_remote_path(directory)
    if base == "/":
        return f"/{name}"
    return f"{base}/{name}"


def parent_remote(path: str) -> str:
    normalized = normalize_remote_path(path)
    if normalized == "/":
        return "/"
    parent = posixpath.dirname(normalized)
    return parent or "/"


def parse_listing(output: str) -> list[PhoneEntry]:
    """Parse ``ls -1Ap`` output into directories-first entries."""

    entries: list[PhoneEntry] = []
    seen: set[str] = set()
    for raw in output.splitlines():
        line = raw.rstrip("\r")
        if not line:
            continue
        is_dir = line.endswith("/")
        name = line[:-1] if is_dir else line
        if not name or name in (".", "..") or name in seen:
            continue
        seen.add(name)
        entries.append(PhoneEntry(name=name, is_dir=is_dir))
    entries.sort(key=lambda entry: (not entry.is_dir, entry.name.casefold(), entry.name))
    return entries


def list_directory(serial: str, path: str, timeout: float = LIST_TIMEOUT) -> list[PhoneEntry]:
    """List one phone directory using adb shell."""

    remote = normalize_remote_path(path)
    output = adb.run(serial, ["shell", f"ls -1Ap -- {shlex.quote(remote)}"], timeout=timeout)
    return parse_listing(output)


def sanitize_local_name(name: str) -> str:
    """Reduce a remote name to a safe local basename."""

    candidate = name.replace("\\", "/").rsplit("/", 1)[-1]
    if candidate in ("", ".", ".."):
        return "phone-file"
    return candidate


def _split_name(name: str) -> tuple[str, str]:
    # Path(".nomedia") has stem ".nomedia" and no suffix; Path("a.tar.gz")
    # splits as ("a.tar", ".gz"), which is fine for collision suffixes.
    path = Path(name)
    return path.stem, path.suffix


def unique_name(name: str, existing: Iterable[str]) -> str:
    """Return ``name``, or ``stem (N).suffix`` if it is already taken."""

    taken = set(existing)
    if name not in taken:
        return name
    stem, suffix = _split_name(name)
    index = 1
    while True:
        candidate = f"{stem} ({index}){suffix}"
        if candidate not in taken:
            return candidate
        index += 1


def unique_destination(directory: Path, name: str, taken: set[str] | None = None) -> Path:
    """Pick a collision-free local path.

    When ``taken`` is provided, the chosen basename is recorded in it so a
    batch of transfers cannot pick the same name twice before files appear.
    """

    used = taken if taken is not None else set()
    safe = sanitize_local_name(name)
    stem, suffix = _split_name(safe)
    candidate = safe
    index = 0
    while candidate in used or (directory / candidate).exists():
        index += 1
        candidate = f"{stem} ({index}){suffix}"
    used.add(candidate)
    return directory / candidate


def _media_scan(serial: str, remote_path: str) -> None:
    uri = "file://" + quote(remote_path, safe="/")
    try:
        adb.run(
            serial,
            [
                "shell",
                "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                f"-d {shlex.quote(uri)}",
            ],
            timeout=10,
        )
    except adb.AdbError as exc:
        log.debug("Media scan broadcast failed: %s", exc)


def push_files(
    serial: str,
    files: list[Path],
    remote_dir: str = REMOTE_DOWNLOAD_DIR,
) -> tuple[int, str]:
    """Push local files to a phone folder, avoiding name collisions."""

    target_dir = normalize_remote_path(remote_dir)
    adb.run(serial, ["shell", f"mkdir -p {shlex.quote(target_dir)}"], timeout=10)
    try:
        taken = {entry.name for entry in list_directory(serial, target_dir)}
    except adb.AdbError:
        taken = set()

    sent = 0
    errors: list[str] = []
    for path in files:
        local = Path(path).expanduser()
        label = local.name or "file"
        remote_name = unique_name(label, taken)
        taken.add(remote_name)
        remote_path = join_remote(target_dir, remote_name)
        try:
            adb.run(serial, ["push", str(local), remote_path], timeout=PUSH_TIMEOUT)
        except (adb.AdbError, OSError) as exc:
            errors.append(f"{label}: {exc}")
            continue
        sent += 1
        _media_scan(serial, remote_path)
    return sent, "\n".join(errors)


def pull_files(
    serial: str,
    remote_paths: list[str],
    destination: Path,
) -> tuple[list[Path], str]:
    """Copy phone files into ``destination``, avoiding local name collisions."""

    folder = Path(destination).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return [], f"{folder}: {exc}"

    taken: set[str] = set()
    saved: list[Path] = []
    errors: list[str] = []
    for remote in remote_paths:
        normalized = normalize_remote_path(remote)
        name = posixpath.basename(normalized.rstrip("/")) or "phone-file"
        if normalized == "/" or remote.endswith("/"):
            errors.append(f"{name}: not a file")
            continue
        local = unique_destination(folder, name, taken)
        try:
            adb.run(serial, ["pull", normalized, str(local)], timeout=PULL_TIMEOUT)
            saved.append(local)
        except (adb.AdbError, OSError) as exc:
            errors.append(f"{name}: {exc}")
            try:
                local.unlink(missing_ok=True)
            except OSError:
                pass
    return saved, "\n".join(errors)
