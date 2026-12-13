"""Unix-socket control channel for the running panel."""

from __future__ import annotations

import logging
import socket

from . import paths

log = logging.getLogger(__name__)


def send(command: str, timeout: float = 2.0) -> str | None:
    """Send a command to the panel; return its reply or None if it is absent."""

    path = str(paths.socket_path())
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        client.connect(path)
        client.sendall((command.strip() + "\n").encode())
        chunks: list[bytes] = []
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
            if b"\n" in chunk:
                break
        return b"".join(chunks).decode("utf-8", "replace").strip()
    except (OSError, socket.timeout):
        return None
    finally:
        client.close()


def running() -> bool:
    return send("status", timeout=0.5) is not None
