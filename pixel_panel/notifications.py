"""Parse Android's notification dump into small desktop-notification records."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PhoneNotification:
    key: str
    package: str
    title: str
    text: str


_IGNORED_PACKAGES = {
    "android",
    "com.android.systemui",
    "com.android.providers.downloads",
}


def _field(block: str, name: str) -> str:
    match = re.search(
        rf"^\s*{re.escape(name)}=(?:Spannable)?String \((.*)\)\s*$",
        block,
        re.MULTILINE,
    )
    if not match:
        return ""
    value = match.group(1).strip()
    if value in ("null", "None"):
        return ""
    return value


def parse_notifications(output: str) -> list[PhoneNotification]:
    records: list[PhoneNotification] = []
    blocks = re.split(r"\n(?=\s*NotificationRecord\()", output)
    for block in blocks:
        if "NotificationRecord(" not in block:
            continue
        if "ONGOING_EVENT" in block or "GROUP_SUMMARY" in block:
            continue
        package_match = re.search(r"\bpkg=(\S+)", block)
        if not package_match:
            continue
        package = package_match.group(1)
        if package in _IGNORED_PACKAGES:
            continue
        key_match = re.search(r"\bkey=([^\s]+)", block)
        title = _field(block, "android.title")
        text = _field(block, "android.text")
        if not title and not text:
            continue
        key = key_match.group(1) if key_match else f"{package}|{title}|{text}"
        records.append(PhoneNotification(key=key, package=package, title=title, text=text))

    # The dump can contain the same key more than once (group summaries and
    # updates); keep the last occurrence.
    unique: dict[str, PhoneNotification] = {}
    for item in records:
        unique[item.key] = item
    return list(unique.values())
