"""Both MCP eras: the 2026-07-28 stateless protocol and the initialize-based ones before it.

A request is modern when its `params._meta` carries
`io.modelcontextprotocol/protocolVersion`. Modern requests name the client's
capabilities on every call, so everything that depends on them (the Files
schema, task handles, download targets) is decided per request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import SERVER_NAME, SERVER_TITLE, VERSION
from .jsonrpc import INVALID_PARAMS, METHOD_NOT_FOUND, UNSUPPORTED_PROTOCOL_VERSION, JsonRpcError

MODERN_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST_LEGACY_VERSION = LEGACY_VERSIONS[0]
BATCH_LEGACY_VERSIONS = frozenset({"2025-03-26", "2024-11-05"})

PROTOCOL_VERSION_META = "io.modelcontextprotocol/protocolVersion"
CLIENT_CAPABILITIES_META = "io.modelcontextprotocol/clientCapabilities"
SERVER_INFO_META = "io.modelcontextprotocol/serverInfo"

SKILLS_EXTENSION = "io.modelcontextprotocol/skills"
TASKS_EXTENSION = "io.modelcontextprotocol/tasks"
FILES_EXTENSION = "io.modelcontextprotocol/files"
MISSING_CLIENT_CAPABILITY = -32021

LIST_TTL_MS = 60 * 60 * 1000
CACHEABLE_METHODS = frozenset({
    "server/discover", "tools/list", "prompts/list", "resources/list", "resources/templates/list",
    "skills/list", "skills/get",
})
TASK_METHODS = frozenset({"tasks/get", "tasks/update", "tasks/cancel"})

SERVER_INFO = {"name": SERVER_NAME, "title": SERVER_TITLE, "version": VERSION}

SERVER_INSTRUCTIONS = (
    "Frames adds Apple device bezels to screenshots and screen recordings on this Mac. "
    "Pass an absolute path on this Mac, or a file you upload, to frames_frame (images) or "
    "frames_frame_video (recordings). frames_recent finds the newest screenshots and recordings. "
    "Frames detects the device from the pixel size; frames_info and frames_video_info show the "
    "match without rendering, and frames_devices lists devices and colors. When several devices "
    "share a pixel size, Frames uses the newest, so an iPhone 17 screenshot gets the iPhone 18 Pro "
    "frame; `primary_match` names the first device of that size, and `device` picks another by "
    "name. That is the expected result, not a mismatch. Results include a "
    "preview image and where each framed file was saved. Frames never replaces a file: a name "
    "that is taken gets a number. Video framing can take minutes; clients with the Tasks "
    "extension get a task to poll. Frames Capability Host holds the folder permissions, so never "
    "grant Desktop or Documents access to Terminal, Python, or the AI app. If a tool says the "
    "host is unavailable, call frames_doctor and follow its fix."
)


@dataclass
class ProtocolContext:
    era: str
    version: str
    method: str
    client_capabilities: dict[str, Any] = field(default_factory=dict)

    @property
    def is_modern(self) -> bool:
        return self.era == "modern"

    def extension(self, name: str) -> dict[str, Any] | None:
        """The client's settings for an extension, or None when it did not declare it."""
        if not self.is_modern:
            return None
        extensions = self.client_capabilities.get("extensions")
        value = extensions.get(name) if isinstance(extensions, dict) else None
        return value if isinstance(value, dict) else None

    @property
    def files(self) -> dict[str, Any] | None:
        return self.extension(FILES_EXTENSION)

    @property
    def tasks(self) -> bool:
        return self.extension(TASKS_EXTENSION) is not None


@dataclass(frozen=True)
class TransportProfile:
    """What the transport the request came in on can do with files."""

    name: str
    max_inline_bytes: int
    upload: bool  # out-of-band upload targets (HTTP only: stdio has no https address)
    download: bool


STDIO = TransportProfile("stdio", max_inline_bytes=48 * 1024 * 1024, upload=False, download=False)
# 4 MiB of file is about 5.6 MB of base64, inside the HTTP endpoint's 8 MiB body limit.
HTTP = TransportProfile("http", max_inline_bytes=4 * 1024 * 1024, upload=True, download=True)


def server_capabilities(context: ProtocolContext, profile: TransportProfile) -> dict[str, Any]:
    capabilities: dict[str, Any] = {
        "tools": {"listChanged": False},
        "resources": {"listChanged": False},
        "prompts": {"listChanged": False},
    }
    if context.is_modern:
        files: dict[str, Any] = {"maxInlineBytes": profile.max_inline_bytes}
        if profile.upload:
            files["upload"] = {}
        capabilities["extensions"] = {
            SKILLS_EXTENSION: {},
            TASKS_EXTENSION: {},
            FILES_EXTENSION: files,
        }
    return capabilities


def context_for_message(
    message: dict[str, Any], *, legacy_version: str | None, legacy_capabilities: dict[str, Any]
) -> ProtocolContext:
    method = str(message.get("method") or "")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    if PROTOCOL_VERSION_META in meta or CLIENT_CAPABILITIES_META in meta:
        # Client capabilities without a version is a modern request missing a required field.
        return _modern_context(method, meta)
    if method == "server/discover":
        raise JsonRpcError(METHOD_NOT_FOUND, "Method not found", request_id=message.get("id"))
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in LEGACY_VERSIONS else LATEST_LEGACY_VERSION
        capabilities = params.get("capabilities") if isinstance(params.get("capabilities"), dict) else {}
        return ProtocolContext("legacy", version, method, capabilities)
    return ProtocolContext("legacy", legacy_version or "2025-03-26", method, legacy_capabilities)


def _modern_context(method: str, meta: dict[str, Any]) -> ProtocolContext:
    requested = meta.get(PROTOCOL_VERSION_META)
    capabilities = meta.get(CLIENT_CAPABILITIES_META)
    if not isinstance(requested, str) or not isinstance(capabilities, dict):
        raise JsonRpcError(
            INVALID_PARAMS,
            f"Modern MCP requests require {PROTOCOL_VERSION_META} and {CLIENT_CAPABILITIES_META} in params._meta.",
            data={"supported": [MODERN_VERSION]},
        )
    if requested != MODERN_VERSION:
        raise JsonRpcError(
            UNSUPPORTED_PROTOCOL_VERSION,
            "Unsupported protocol version",
            data={"supported": [MODERN_VERSION], "requested": requested},
        )
    return ProtocolContext("modern", requested, method, capabilities)


def wrap_result(result: dict[str, Any], context: ProtocolContext) -> dict[str, Any]:
    """Add what 2026-07-28 requires on every result; legacy results pass through."""
    if not context.is_modern:
        return result
    wrapped = dict(result)
    wrapped.setdefault("resultType", "complete")
    if context.method in CACHEABLE_METHODS:
        # tools/list depends on the capabilities the request declared, which
        # the request itself carries, so a shared cache keyed on it is safe.
        wrapped.setdefault("ttlMs", LIST_TTL_MS)
        wrapped.setdefault("cacheScope", "public")
    elif context.method == "resources/read":
        # Job outputs are this person's and change with every job.
        wrapped.setdefault("ttlMs", 0)
        wrapped.setdefault("cacheScope", "private")
    meta = dict(wrapped.get("_meta") or {})
    meta.setdefault(SERVER_INFO_META, SERVER_INFO)
    wrapped["_meta"] = meta
    return wrapped
