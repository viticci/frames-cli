"""File inputs: a path on this Mac, or a file the AI app uploads.

MCP's draft Files extension (`io.modelcontextprotocol/files`, revision
2026-07-28) marks a file argument with `x-mcp-file`. The app fills it with a
`FileInput` object: `id`, `name`, `mimeType`, `size`, and either `data`
(base64, inline) or nothing, in which case the bytes go out of band to an
upload target the server names (see uploads.py, HTTP only).

A client that never declared the extension sees only the path form, so a
model is never asked to type base64. Inline `data` is still accepted from
any client, as the extension requires.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jsonrpc import INVALID_PARAMS, JsonRpcError

FILES_EXTENSION = "io.modelcontextprotocol/files"
MiB = 1024 * 1024

IMAGE_TYPES = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/heic": ".heic", "image/heif": ".heic",
    "image/tiff": ".tiff", "image/webp": ".webp",
}
VIDEO_TYPES = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/x-m4v": ".m4v"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".heic", ".tiff", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
MAX_SIZE = {"image": 100 * MiB, "video": 4096 * MiB}
# RFC 9110 type/subtype, optionally with parameters; no control characters.
MEDIA_TYPE = re.compile(r"\A[A-Za-z0-9!#$&^_.+-]{1,127}/[A-Za-z0-9!#$&^_.+-]{1,127}([ \t]*;[\x20-\x7e]*)?\Z")


class FileInputError(ValueError):
    """A file argument the tool cannot use; reported as a tool error, not a protocol error."""


def file_input_schema(kind: str) -> dict[str, Any]:
    """The `FileInput` object schema, marked with `x-mcp-file`."""
    types = IMAGE_TYPES if kind == "image" else VIDEO_TYPES
    extensions = IMAGE_EXTENSIONS if kind == "image" else VIDEO_EXTENSIONS
    return {
        "type": "object",
        "x-mcp-file": {"accept": [*types, *sorted(extensions)], "maxSize": MAX_SIZE[kind]},
        "properties": {
            "id": {"type": "string", "minLength": 1, "maxLength": 128},
            "name": {"type": "string"},
            "mimeType": {"type": "string"},
            "size": {"type": "integer", "minimum": 0},
            "digest": {
                "type": "object",
                "properties": {"algorithm": {"const": "sha-256"}, "value": {"type": "string"}},
                "required": ["algorithm", "value"],
            },
            "data": {"type": "string"},
        },
        "required": ["id", "mimeType", "size"],
    }


def path_schema(kind: str) -> dict[str, Any]:
    noun = "screenshot or image" if kind == "image" else "screen recording or video"
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": 4096,
        "description": f"Absolute path to a {noun} or a folder of them on this Mac (the Mac running Frames).",
    }


def input_item_schema(kind: str, files_enabled: bool) -> dict[str, Any]:
    if not files_enabled:
        return path_schema(kind)
    return {"anyOf": [path_schema(kind), file_input_schema(kind)]}


@dataclass(frozen=True)
class FileRef:
    """One validated FileInput from the arguments."""

    id: str
    name: str | None
    mime_type: str
    size: int
    data: str | None
    digest: str | None

    @property
    def inline(self) -> bool:
        return self.data is not None or self.size == 0


def parse_file_input(value: dict[str, Any], where: str) -> FileRef:
    """Check a FileInput's shape. Size, type and bytes are checked later."""
    allowed = {"id", "name", "mimeType", "size", "digest", "data"}
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise JsonRpcError(INVALID_PARAMS, f"{where} has an unknown field: {unknown[0]}")
    file_id = value.get("id")
    if not isinstance(file_id, str) or not 1 <= len(file_id) <= 128:
        raise JsonRpcError(INVALID_PARAMS, f"{where}.id must be 1 to 128 characters")
    mime_type = value.get("mimeType")
    if not isinstance(mime_type, str) or not MEDIA_TYPE.match(mime_type):
        raise JsonRpcError(INVALID_PARAMS, f"{where}.mimeType must be a media type such as image/png")
    size = value.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise JsonRpcError(INVALID_PARAMS, f"{where}.size must be a whole number of bytes")
    name = value.get("name")
    if name is not None and not isinstance(name, str):
        raise JsonRpcError(INVALID_PARAMS, f"{where}.name must be a string")
    data = value.get("data", None) if "data" in value else None
    if "data" in value and not isinstance(value["data"], str):
        # The extension: a `data` of null is undecodable inline data.
        raise FileInputError(f"{where}.data must be base64 text.")
    digest = None
    if "digest" in value:
        raw = value["digest"]
        if not isinstance(raw, dict) or raw.get("algorithm") != "sha-256" or not isinstance(raw.get("value"), str):
            raise JsonRpcError(INVALID_PARAMS, f"{where}.digest must be {{algorithm: sha-256, value}}")
        digest = raw["value"]
    return FileRef(file_id, name, mime_type, size, data, digest)


def check_metadata(ref: FileRef, kind: str) -> None:
    """Every check that needs no bytes: size limit and accepted type."""
    if ref.size == 0:
        raise FileInputError(f"{display(ref)} is empty.")
    if ref.size > MAX_SIZE[kind]:
        raise FileInputError(f"{display(ref)} is {ref.size} bytes; the limit is {MAX_SIZE[kind]} bytes.")
    if extension_for(ref, kind) is None:
        noun = "an image (PNG, JPEG, HEIC, TIFF or WebP)" if kind == "image" else "a video (MP4, MOV or M4V)"
        raise FileInputError(f"{display(ref)} is {ref.mime_type}; this tool needs {noun}.")


def media_type_for(ref: FileRef, kind: str) -> str:
    """The media type Frames requires for this file, from its own table, never the client's text."""
    types = IMAGE_TYPES if kind == "image" else VIDEO_TYPES
    declared = ref.mime_type.split(";", 1)[0].strip().lower()
    if declared in types:
        return declared
    extension = extension_for(ref, kind)
    return next((media for media, suffix in types.items() if suffix == extension), "application/octet-stream")


def extension_for(ref: FileRef, kind: str) -> str | None:
    types = IMAGE_TYPES if kind == "image" else VIDEO_TYPES
    extensions = IMAGE_EXTENSIONS if kind == "image" else VIDEO_EXTENSIONS
    declared = ref.mime_type.split(";", 1)[0].strip().lower()
    if declared in types:
        return types[declared]
    suffix = Path(ref.name or "").suffix.lower()
    return suffix if suffix in extensions else None


def display(ref: FileRef) -> str:
    return f"File {ref.name!r}" if ref.name else f"File {ref.id!r}"


def decode_inline(ref: FileRef) -> bytes:
    if ref.size == 0:
        return b""
    try:
        raw = base64.b64decode(ref.data or "", validate=True)
    except (binascii.Error, ValueError):
        raise FileInputError(f"{display(ref)} has data that is not valid base64.") from None
    if len(raw) != ref.size:
        raise FileInputError(f"{display(ref)} declares {ref.size} bytes but its data holds {len(raw)}.")
    if ref.digest is not None and digest_b64url(raw) != ref.digest.rstrip("="):
        raise FileInputError(f"{display(ref)} does not match its SHA-256 digest.")
    return raw


def digest_b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")


def sniff(head: bytes) -> str | None:
    """`image` or `video` from a file's first bytes, or None for anything else."""
    if head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff"):
        return "image"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis", b"hevc"):
            return "image"
        return "video"
    if head[4:8] in (b"moov", b"wide", b"mdat", b"free", b"skip"):
        return "video"  # QuickTime files written before ftyp existed
    return None


def safe_name(ref: FileRef, kind: str, taken: set[str] | None = None) -> str:
    """A file name for a staged upload: the client's base name, cleaned, with a usable extension.

    `taken` holds the lowercased stems of the call's other inputs. Two pasted
    files are often both `image.png`, or have no name at all; a number keeps
    their framed copies apart.
    """
    raw = (ref.name or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = unicodedata.normalize("NFC", raw)
    raw = re.sub(r"[\x00-\x1f\x7f/:]", "", raw).strip().lstrip(".")
    stem = Path(raw).stem[:120] or ("screenshot" if kind == "image" else "recording")
    extension = extension_for(ref, kind) or (".png" if kind == "image" else ".mp4")
    suffix = Path(raw).suffix.lower()
    if suffix in (IMAGE_EXTENSIONS if kind == "image" else VIDEO_EXTENSIONS):
        extension = suffix
    if taken is not None:
        base, number = stem, 2
        while stem.lower() in taken:
            stem = f"{base} {number}"
            number += 1
        taken.add(stem.lower())
    return f"{stem}{extension}"


def write_exclusive(path: Path, raw: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(raw)


def check_bytes(path: Path, ref: FileRef, kind: str) -> None:
    """Re-check what arrived: size and what the bytes really are."""
    actual = path.stat().st_size
    if actual != ref.size:
        raise FileInputError(f"{display(ref)} arrived as {actual} bytes, not the {ref.size} it declared.")
    with open(path, "rb") as handle:
        found = sniff(handle.read(32))
    if found != kind:
        raise FileInputError(f"{display(ref)} is not {'an image' if kind == 'image' else 'a video'} Frames can read.")
    if ref.digest is not None:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
        actual = base64.urlsafe_b64encode(digest.digest()).decode("ascii").rstrip("=")
        if actual != ref.digest.rstrip("="):
            raise FileInputError(f"{display(ref)} does not match its SHA-256 digest.")
