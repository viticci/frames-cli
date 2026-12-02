"""Talk to Frames Capability Host over its Unix socket (host/PROTOCOL.md)."""

from __future__ import annotations

import json
import socket
import struct
from pathlib import Path
from typing import Any

from . import HOST_PROTOCOL
from .paths import socket_path

MAX_RESPONSE = 4 * 1024 * 1024
FIX = "Run `frames host status` on the Mac, and `frames host install` if the host is missing."


class HostUnavailable(RuntimeError):
    """Nothing answers on the socket: the host is not installed or not running."""

    code = "capability_host_unavailable"

    def __init__(self, detail: str):
        super().__init__(f"Frames Capability Host is not answering ({detail}). {FIX}")


class HostError(RuntimeError):
    """The host answered with `ok: false`."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _read_exact(connection: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        chunk = connection.recv(count - len(chunks))
        if not chunk:
            raise HostUnavailable("the connection closed early")
        chunks.extend(chunk)
    return bytes(chunks)


def call(op: str, *, timeout: float = 10.0, path: Path | None = None, **fields: Any) -> dict[str, Any]:
    """Send one request and return the host's answer. Raises on `ok: false`."""
    request = json.dumps({"protocol": HOST_PROTOCOL, "op": op, **fields}).encode("utf-8")
    target = str(path or socket_path())
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(timeout)
    try:
        try:
            connection.connect(target)
        except FileNotFoundError:
            raise HostUnavailable("no socket at " + target) from None
        except (ConnectionRefusedError, OSError) as error:
            raise HostUnavailable(error.strerror or str(error)) from None
        try:
            connection.sendall(struct.pack(">I", len(request)) + request)
            (length,) = struct.unpack(">I", _read_exact(connection, 4))
            if length > MAX_RESPONSE:
                raise HostUnavailable("the answer was too large")
            answer = json.loads(_read_exact(connection, length).decode("utf-8"))
        except socket.timeout:
            raise HostUnavailable(f"no answer within {timeout:g} seconds") from None
        except (OSError, ValueError) as error:
            raise HostUnavailable(str(error)) from None
    finally:
        connection.close()
    if not isinstance(answer, dict):
        raise HostUnavailable("the answer was not a JSON object")
    if answer.get("ok") is not True:
        code = str(answer.get("code") or "host_error")
        message = str(answer.get("message") or "The host refused the request.")
        if code == "protocol_mismatch":
            message += " Rebuild and reinstall Frames Capability Host so it matches this frames."
        raise HostError(code, message)
    return answer
