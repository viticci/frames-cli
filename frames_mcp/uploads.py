"""Out-of-band file transfer for the Streamable HTTP endpoint (Files extension).

Uploads follow the draft `io.modelcontextprotocol/files` flow:

1. The client calls a tool with a FileInput that has no `data`.
2. The server checks everything it can without the bytes, then answers
   `resultType: "input_required"` with a signed `requestState` and, in
   `_meta` under the extension's name, one `path` target per file.
3. The client PUTs each file's bytes to its target, under the MCP address,
   with its MCP bearer token (`credentials: "include"`).
4. The client retries the same call with `requestState`. The server verifies
   the state, the arguments, and the bytes, consumes the state once (a
   repeated retry would frame the files twice), and runs the tool.

Downloads go the other way: a finished tool lists each output as a `path`
target in its result's `_meta`, and the client GETs it with its token.

Everything here lives in the one long-running HTTP server process. stdio has
no https address, so the extension forbids these targets there; stdio
clients send files inline instead.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

from .files import FILES_EXTENSION, FileRef
from .jsonrpc import INVALID_PARAMS, JsonRpcError
from .paths import ensure_private_dir, uploads_root

UPLOAD_WINDOW = 30 * 60  # seconds to start an upload; also the requestState lifetime
DOWNLOAD_WINDOW = 60 * 60
CHUNK = 1 << 20


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _timestamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(value: Any) -> Any:
    """Arguments in a form where JSON instance equality is byte equality.

    Member order and number spelling (`1` against `1.0`) must not matter
    when the retry's arguments are compared with the original's.
    """
    if isinstance(value, dict):
        return {key: canonical(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [canonical(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def arguments_digest(tool: str, arguments: dict[str, Any]) -> str:
    encoded = json.dumps([tool, canonical(arguments)], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass
class Upload:
    path: Path
    size: int
    mime_type: str
    principal: str
    expires: float
    claimed: bool = False  # a PUT has started; the target takes one write
    complete: bool = False  # every declared byte is on disk


@dataclass
class Download:
    path: Path
    principal: str
    expires: float
    mime_type: str
    size: int


class FileTransfers:
    """Upload targets, download targets, and the requestStates that bind them."""

    def __init__(self, *, root: Path | None = None):
        self._key = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._uploads: dict[str, Upload] = {}
        self._downloads: dict[str, Download] = {}
        self._consumed: dict[str, float] = {}
        self._root = root

    @property
    def root(self) -> Path:
        return ensure_private_dir(self._root or uploads_root())

    # ── Upload requests ────────────────────────────────────────────────────

    def upload_request(self, tool: str, arguments: dict[str, Any], principal: str,
                       refs: list[tuple[FileRef, str]]) -> dict[str, Any]:
        """An InputRequiredResult whose `_meta` has one target per file that has no data.

        Each file comes with the media type Frames will require, taken from
        its own table rather than from the client's `mimeType` text.
        """
        # Whole seconds, so a target never outlives the requestState it was issued under.
        expires = int(time.time()) + UPLOAD_WINDOW
        targets = []
        files: dict[str, str] = {}
        with self._lock:
            self._expire()
            for ref, media_type in refs:
                upload_id = secrets.token_urlsafe(24)
                self._uploads[upload_id] = Upload(self.root / upload_id, ref.size, media_type, principal, expires)
                files[ref.id] = upload_id
                targets.append({
                    "fileId": ref.id,
                    "path": f"/uploads/{upload_id}",
                    "method": "PUT",
                    "headers": {"Content-Type": media_type},
                    "credentials": "include",
                    "expiresAt": _timestamp(expires),
                })
        state = {
            "v": 1,
            "tool": tool,
            "args": arguments_digest(tool, arguments),
            "principal": principal,
            "files": files,
            "exp": expires,
            "nonce": secrets.token_urlsafe(16),
            "uploadIssued": True,
        }
        return {"resultType": "input_required", "requestState": self._sign(state),
                "_meta": {FILES_EXTENSION: {"uploads": targets}}}

    # A retry follows the extension's order: verify the state and what it is
    # bound to, confirm the bytes arrived, and only then consume the state.
    # A retry that comes too early is refused without using the state up.

    def verify(self, request_state: Any, tool: str, arguments: dict[str, Any], principal: str) -> dict[str, Any]:
        """Steps 1 and 2: a state this server issued, unused, for this call and caller. Else -32602."""
        state = self._verify(request_state)
        with self._lock:
            if str(state.get("nonce")) in self._consumed:
                raise JsonRpcError(INVALID_PARAMS, "requestState was already used")
        if state.get("tool") != tool or state.get("args") != arguments_digest(tool, arguments):
            raise JsonRpcError(INVALID_PARAMS, "requestState belongs to a different tool call")
        if state.get("principal") != principal:
            raise JsonRpcError(INVALID_PARAMS, "requestState belongs to a different caller")
        return state

    def arrived(self, state: dict[str, Any]) -> tuple[dict[str, Path], list[str]]:
        """Step 3: the files whose bytes are all here, and the ids still missing."""
        ready: dict[str, Path] = {}
        missing: list[str] = []
        with self._lock:
            for file_id, upload_id in (state.get("files") or {}).items():
                upload = self._uploads.get(upload_id)
                if upload is not None and upload.complete and upload.path.is_file():
                    ready[file_id] = upload.path
                else:
                    missing.append(file_id)
        return ready, missing

    def consume(self, state: dict[str, Any]) -> None:
        """Step 4: use the state once. Framing twice would make duplicate files."""
        with self._lock:
            nonce = str(state.get("nonce"))
            if nonce in self._consumed:
                raise JsonRpcError(INVALID_PARAMS, "requestState was already used")
            self._consumed[nonce] = float(state["exp"])
            for upload_id in (state.get("files") or {}).values():
                self._uploads.pop(upload_id, None)

    # ── HTTP side ──────────────────────────────────────────────────────────

    def receive(self, upload_id: str, principal: str, length: int, content_type: str | None,
                stream: BinaryIO) -> tuple[int, str]:
        """Store one PUT body. Returns an HTTP status and a short message."""
        with self._lock:
            self._expire()
            upload = self._uploads.get(upload_id)
            if upload is None or upload.principal != principal:
                return 404, "No upload is waiting at this address."
            if upload.claimed:
                return 409, "This upload target accepts one write."
            if length != upload.size:
                return 400, f"This upload must be exactly {upload.size} bytes."
            if content_type != upload.mime_type:
                return 400, "Content-Type must match the upload request."
            upload.claimed = True  # claim it before the slow part
        try:
            descriptor = os.open(upload.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                remaining = length
                while remaining:
                    chunk = stream.read(min(CHUNK, remaining))
                    if not chunk:
                        raise OSError("the upload ended early")
                    handle.write(chunk)
                    remaining -= len(chunk)
        except OSError as error:
            upload.path.unlink(missing_ok=True)
            with self._lock:
                self._uploads.pop(upload_id, None)
            return 400, f"The upload failed: {error}"
        with self._lock:
            upload.complete = True
        return 201, "Stored."

    def download_target(self, path: Path, *, name: str, mime_type: str, size: int, sha256_hex: str,
                        principal: str) -> dict[str, Any]:
        token = secrets.token_urlsafe(24)
        expires = time.time() + DOWNLOAD_WINDOW
        with self._lock:
            self._expire()
            self._downloads[token] = Download(path, principal, expires, mime_type, size)
        return {
            "name": name,
            "mimeType": mime_type,
            "size": size,
            "digest": {"algorithm": "sha-256", "value": _b64(bytes.fromhex(sha256_hex))},
            "path": f"/downloads/{token}",
            "credentials": "include",
            "expiresAt": _timestamp(expires),
        }

    def download(self, token: str, principal: str) -> Download | None:
        with self._lock:
            self._expire()
            entry = self._downloads.get(token)
        if entry is None or entry.principal != principal or not entry.path.is_file():
            return None
        return entry

    # ── Internals ──────────────────────────────────────────────────────────

    def _sign(self, state: dict[str, Any]) -> str:
        body = _b64(json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        mac = hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest()
        return f"{body}.{_b64(mac)}"

    def _verify(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, str) or value.count(".") != 1:
            raise JsonRpcError(INVALID_PARAMS, "requestState is not one this server issued")
        body, mac = value.split(".")
        expected = _b64(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(mac, expected):
            raise JsonRpcError(INVALID_PARAMS, "requestState is not one this server issued (or the server restarted)")
        try:
            state = json.loads(_unb64(body))
        except ValueError:
            raise JsonRpcError(INVALID_PARAMS, "requestState is damaged") from None
        if not isinstance(state, dict) or state.get("v") != 1 or float(state.get("exp", 0)) < time.time():
            raise JsonRpcError(INVALID_PARAMS, "requestState has expired; call the tool again to upload anew")
        return state

    def _expire(self) -> None:
        """Forget targets and consumed states past their time; delete unclaimed bytes."""
        moment = time.time()
        for upload_id, upload in list(self._uploads.items()):
            if upload.expires < moment:
                upload.path.unlink(missing_ok=True)
                del self._uploads[upload_id]
        for token, entry in list(self._downloads.items()):
            if entry.expires < moment:
                del self._downloads[token]
        for nonce, expires in list(self._consumed.items()):
            if expires < moment:
                del self._consumed[nonce]
